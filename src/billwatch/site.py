"""Build a static website from the billwatch database.

    billwatch site --out site            # then deploy the folder, e.g. to Cloudflare Pages

Design context: `.impeccable.md` (calm, factual, editorial record; WCAG 2.2 AA).
Each bill page answers a visitor's questions in order: what is it, what powers, how
serious, is it law yet, what can I do, where is the proof.

Every value from APH is HTML-escaped. Links are relative, so the output works at any
address and from a local folder. Pages have no inline scripts, so a strict
Content-Security-Policy (see _HEADERS) applies. Analytics are off unless the caller
gives Cloudflare Web Analytics: a site token (we add the beacon) or "auto" (Cloudflare
Pages injects it). Either way the beacon's two hosts join the CSP.
Each page carries the APH attribution that the CC BY-NC-ND 4.0 licence needs, and the billwatch disclaimer.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from . import diff as diff_mod
from . import in_short
from .in_short import person as _person

DEFAULT_BASE_URL = "https://billwatch-au.pages.dev"
SOURCE_URL = "https://github.com/nospi/billwatch"
CF_BEACON_SRC = "https://static.cloudflareinsights.com/beacon.min.js"
DISCLAIMER = "billwatch shows clauses to read. It does not give legal conclusions."
ATTRIBUTION = (
    "Bill text and committee details come from the "
    '<a href="https://www.aph.gov.au/">Parliament of Australia website</a>. '
    "We quote them without change. Licence: "
    '<a href="https://creativecommons.org/licenses/by-nc-nd/4.0/">CC BY-NC-ND 4.0</a>.'
)
QUOTES_PER_RULE = 5
FIND_MEMBER_URL = "https://www.aph.gov.au/Senators_and_Members"
SUBMISSION_GUIDE_URL = (
    "https://www.aph.gov.au/Parliamentary_Business/Committees/"
    "Getting_Involved_in_Parliamentary_Committees"
)
EXAMPLE_SEARCHES = ("digital ID", "search warrant", "secrecy", "self-incrimination", "ACIC")


def e(value) -> str:
    """HTML-escape any value (None becomes an empty string)."""
    return "" if value is None else html.escape(str(value), quote=True)


def build(
    store,
    rules,
    out: Path,
    base_url: str = DEFAULT_BASE_URL,
    search: bool = True,
    analytics: str | None = None,
) -> dict:
    """Write the whole site to `out` (replacing it). Returns counts for the caller.

    `analytics` turns on Cloudflare Web Analytics. Give a site token to add the beacon to
    each page, or "auto" when Cloudflare Pages injects the beacon itself (the one-click
    setup); "auto" only opens the CSP. Off by default, so a self-hosted copy never reports
    to anyone.
    """
    # The JSON shapes are the CLI's `--json` shapes; import here to avoid a cycle.
    from . import cli

    cli.relink_inquiries(store)  # title links found since the last fetch; no network
    now = datetime.now(UTC)
    # Empty the folder but keep it: it can be a mounted volume, which cannot be removed.
    out.mkdir(parents=True, exist_ok=True)
    for child in out.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    (out / "assets" / "fonts").mkdir(parents=True)
    (out / "assets" / "style.css").write_text(_CSS)
    (out / "assets" / "search.js").write_text(_SEARCH_JS)
    (out / "assets" / "site.js").write_text(_SITE_JS)
    fonts = resources.files("billwatch").joinpath("static", "fonts")
    for f in fonts.iterdir():
        (out / "assets" / "fonts" / f.name).write_bytes(f.read_bytes())
    if analytics and not re.fullmatch(r"[A-Za-z0-9]{16,64}|auto", analytics):
        raise ValueError('Cloudflare Web Analytics: give "auto" or a token of letters and digits.')
    (out / "_headers").write_text(_headers(analytics))
    (out / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n")

    labels = {r.id: r for r in rules}
    bills = sorted(store.query(), key=lambda b: b["activity"] or "", reverse=True)
    full = {b["id"]: cli._bill_json(store, b) for b in bills}
    summary = {b["id"]: cli._bill_summary(b) for b in bills}

    # Amended bills: compare the introduced text with the latest text, once.
    amended: dict[str, tuple[dict, dict, diff_mod.Comparison]] = {}
    for bid in store.amended():
        vs = store.versions(bid, "bill")
        cmp = diff_mod.compare(store.chunks(vs[0]["id"]), store.chunks(vs[-1]["id"]), rules)
        amended[bid] = (vs[0], vs[-1], cmp)

    deadlines = _open_deadlines(store, cli)
    others = _other_inquiries(store, cli)
    open_inquiry = {x["id"]: d for d in deadlines for x in d["bills"]}
    facts = {b["id"]: _facts(b, full[b["id"]], labels, open_inquiry.get(b["id"])) for b in bills}
    ctx = _Ctx(out, now, base_url, search, analytics)
    ctx.labels = labels

    _index(ctx, bills, facts, deadlines, amended)
    _bills_list(ctx, bills, facts)
    plain_names = {rid: _short_plain(r) for rid, r in labels.items()}
    for b in bills:
        chunks, heads = _bill_text(store, b)
        a = amended.get(b["id"])
        changed = a and sum(a[2].counts().values())
        short = in_short.sentences(
            b,
            chunks,
            facts[b["id"]]["status"],
            facts[b["id"]]["powers"],
            plain_names,
            f"{{root}}bills/{b['id']}/changes/" if changed else None,
        )
        full[b["id"]]["in_short"] = html.unescape(re.sub(r"<[^>]+>", "", " ".join(short)))
        _bill_page(
            ctx,
            b,
            full[b["id"]],
            facts[b["id"]],
            a,
            labels,
            {c["ref"]: c["text"] for c in chunks},
            short,
            heads,
            _facts_grid(in_short.key_facts(b, chunks)),
        )
        if b["id"] in amended:
            _changes_page(ctx, b, *amended[b["id"]], labels)
    _deadlines_page(ctx, deadlines, facts, others)
    _amended_page(ctx, amended, bills, facts, labels)
    _flags_pages(ctx, bills, full, facts, labels)
    _guide_page(ctx)
    _updates_page(ctx, labels)
    _about_page(ctx)
    _search_page(ctx)
    _not_found(ctx)
    _feeds(ctx, bills, summary, deadlines, facts, labels)
    _api(ctx, bills, summary, full, deadlines, amended, store)
    _sitemap(ctx)

    indexed = _run_pagefind(out) if search else False
    return {"pages": len(ctx.pages), "bills": len(bills), "search": indexed}


# --------------------------------------------------------------------- data


def _open_deadlines(store, cli) -> list[dict]:
    """Open inquiries into bills, soonest first (same rule as `billwatch deadlines`)."""
    rows = []
    for i in store.inquiries():
        left = cli._days_left(i["closes"])
        accepting = "accepting" in (i["status"] or "").lower()
        if i["bills"] and ((left is not None and left >= 0) or (left is None and accepting)):
            rows.append(cli._inquiry_json(store, i))
    rows.sort(key=lambda r: r["days_left"] if r["days_left"] is not None else 10_000)
    return rows


def _other_inquiries(store, cli) -> list[dict]:
    """Open inquiries that are not linked to a bill (topic inquiries and some reviews)."""
    rows = []
    for i in store.inquiries():
        left = cli._days_left(i["closes"])
        if not i["bills"] and left is not None and left >= 0:
            rows.append(cli._inquiry_json(store, i))
    rows.sort(key=lambda r: r["days_left"])
    return rows


def _bill_text(store, b: dict) -> tuple[list[dict], list[dict]]:
    """Clauses and headings of the bill text that the flags were found in (latest version)."""
    v = store.version(b["bill_doc"]) if b["bill_doc"] else None
    if v is None:
        versions = store.versions(b["id"], "bill")
        v = versions[-1] if versions else None
    return (store.chunks(v["id"]), store.headings(v["id"])) if v else ([], [])


# Official status -> what a visitor understands.
_STATUS = {
    "Before Reps": "Before the House of Representatives",
    "Before Senate": "Before the Senate",
    "Passed Both Houses": "Passed by Parliament, waiting for royal assent",
    "Act": "Now law",
    "Assent": "Now law",
    "Not Proceeding": "Not going ahead",
}
# Plain names for the rights in a Statement of Compatibility (formal name shown after).
_RIGHT_PLAIN = {
    "Privacy": "Privacy",
    "Fair trial / fair hearing": "A fair trial",
    "Freedom from self-incrimination": "Not giving evidence against yourself",
    "Presumption of innocence": "Innocent until proven guilty",
    "Liberty / freedom from arbitrary detention": "Not being locked up without good reason",
    "Freedom of movement": "Moving freely, and leaving Australia",
    "Freedom of expression": "Free speech",
    "Freedom of association": "Joining groups",
    "Peaceful assembly": "Meeting in peaceful groups",
    "Equality / non-discrimination": "Equal treatment",
    "Effective remedy": "A way to fix a wrong done to you",
    "Double jeopardy": "Not being tried twice for the same crime",
    "Rights of the child": "Children's rights",
    "Social security": "Social security",
    "Work": "Work",
    "Health": "Health",
    "Torture / cruel treatment": "Freedom from torture and cruel treatment",
    "Non-refoulement": "Not being sent back to danger",
}


def _right_html(name: str) -> str:
    plain = _RIGHT_PLAIN.get(name, name)
    if plain == name:
        return e(name)
    return f"{e(plain)} <span class='term'>({e(name)})</span>"


def _plain_html(rule) -> str:
    """A rule's plain phrase, with its bracketed official term marked as a term."""
    text = rule.plain or rule.label.lower()
    m = re.match(r"(.*?)\s*(\([^)]*\))\s*$", text)
    if not m:
        return e(text)
    return f"{e(m.group(1))} <span class='term'>{e(m.group(2))}</span>"


_STEPS = ("Introduced", "Debated", "Passed one House", "Passed Parliament", "Law")


def _facts(b: dict, j: dict, labels: dict, inquiry: dict | None) -> dict:
    """Plain-language facts about a bill, shared by every page that lists it."""
    counts: dict[str, int] = {}
    for f in j["flags"]:
        counts[f["rule"]] = counts.get(f["rule"], 0) + 1
    order = sorted(counts, key=lambda r: (-(labels[r].weight if r in labels else 0), -counts[r]))
    rights = j["rights_in_statement_of_compatibility"] or []
    status = b["status"] or ""
    return {
        "status": _STATUS.get(status, status or "Status not known"),
        "active": status.startswith("Before") or status == "Passed Both Houses",
        "law": status in ("Act", "Assent"),
        "stopped": status == "Not Proceeding",
        "step": _step(b),
        "powers": [(r, counts[r]) for r in order],
        "limited": [r["name"] for r in rights if r["limited"]],
        "rights": rights,
        "has_soc": j["rights_in_statement_of_compatibility"] is not None,
        "inquiry": inquiry,
        "kind": "Private member's bill"
        if b["type"] == "Private"
        else f"{b['type'] or ''} bill".strip(),
    }


def _step(b: dict) -> int:
    """Position on the 5-step track, 1 = introduced ... 5 = law."""
    status = b["status"] or ""
    events = " | ".join(s["event"].lower() for s in b["progress"] or [])
    if status in ("Act", "Assent") or re.search(r"(^|\| )(assent|\d{4})( |$|\|)", events):
        return 5
    if status == "Passed Both Houses" or "finally passed both houses" in events:
        return 4
    if "third reading agreed" in events:
        return 3
    if "second reading" in events:
        return 2
    return 1


class _Ctx:
    def __init__(self, out: Path, now: datetime, base_url: str, search: bool, analytics=None):
        self.out, self.now, self.base_url, self.search = out, now, base_url.rstrip("/"), search
        self.analytics = analytics
        self.pages: list[str] = []

    def write(self, path: str, title: str, body: str, description: str = "", section: str = ""):
        """Write an HTML page at `path` (e.g. "bills/r7454/"). Links inside use `{root}`."""
        depth = path.count("/")
        root = "../" * depth
        target = (
            self.out / path / "index.html" if path.endswith("/") or not path else self.out / path
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        page = _layout(root, title, body, description, self, section)
        target.write_text(_external(page.replace("{root}", root)))
        if path != "404.html":
            self.pages.append(path)


# -------------------------------------------------------------------- pages


def _index(ctx, bills, facts, deadlines, amended):
    watch = [b for b in bills if facts[b["id"]]["active"] and facts[b["id"]]["powers"]]
    watch.sort(key=lambda b: (-len(facts[b["id"]]["powers"]), -(b["score"] or 0)))
    late = [(bid, a) for bid, a in amended.items() if a[2].gained]
    late.sort(key=lambda x: -len({h.rule for h in x[1][2].gained}))
    by_id = {b["id"]: b for b in bills}
    cutoff = (ctx.now - timedelta(days=14)).isoformat()
    new = sorted(
        (b for b in bills if (b["updated"] or "") >= cutoff),
        key=lambda b: b["updated"],
        reverse=True,
    )
    examples = " ".join(f'<a href="{{root}}search/?q={e(q)}">{e(q)}</a>' for q in EXAMPLE_SEARCHES)
    body = f"""
<section class="hero">
  <h1>What is Parliament changing?</h1>
  <p class="lede">Find a bill. See the powers it gives, how far it has gone, and when you can have your say.</p>
  {_search_form("hero")}
  <p class="examples">Try: {examples}</p>
  <p class="newhere">New here? <a href="{{root}}guide/">How to read billwatch</a> · <a href="{{root}}updates/">Get updates</a></p>
</section>

<section aria-labelledby="h-deadlines">
  <h2 id="h-deadlines">Have your say before these dates</h2>
  {_deadline_list(deadlines[:5], facts, compact=True) if deadlines else _empty("No committee is asking for views on a bill right now.")}
  <p class="more"><a href="{{root}}deadlines/">All open inquiries</a></p>
</section>

<section aria-labelledby="h-new">
  <h2 id="h-new">New this fortnight</h2>
  {_bill_rows(new[:6], facts, ctx.labels, rail_kind="date") if new else _empty("No new bills in the last 14 days. Parliament may not be sitting.")}
  <p class="more"><a href="{{root}}updates/">Get new bills as they appear</a></p>
</section>

<section aria-labelledby="h-watch">
  <h2 id="h-watch">Not law yet: bills with the most kinds of power</h2>
  {_bill_rows(watch[:6], facts, ctx.labels) if watch else _empty("No bill before Parliament has clauses that billwatch checks for.")}
  <p class="more"><a href="{{root}}bills/">All {len(bills)} bills</a></p>
</section>

<section aria-labelledby="h-late">
  <h2 id="h-late">Powers added late</h2>
  {_late_list(late[:4], by_id, facts, ctx.labels) if late else _empty("No bill had these clauses added after it was introduced.")}
  <p class="more"><a href="{{root}}amended/">All bills changed late</a></p>
</section>
"""
    ctx.write(
        "",
        "billwatch",
        body,
        "See what bills in Parliament do, and when you can have your say.",
        "home",
    )


def _bills_list(ctx, bills, facts):
    body = f"""
<h1>All bills</h1>
<p class="lede">{len(bills)} bills of the current Parliament, most recent activity first. To
narrow the list by status, power or bill type, <a href="{{root}}search/">use search</a>.</p>
{_bill_rows(bills, facts, ctx.labels)}
"""
    ctx.write("bills/", "All bills", body, "Every bill billwatch has read.", "bills")


def _bill_page(ctx, b, j, f, amended, labels, clause_texts=None, short=None, heads=None, grid=None):
    bid = b["id"]
    filters = _pagefind_filters(b, f, labels)
    who = j["sponsor_or_portfolio"]
    if who:
        who = (
            f"{who} portfolio"
            if f["kind"].startswith("Government")
            else f"introduced by {_person(who)}"
        )
    sub = " · ".join(e(x) for x in (f["kind"], who) if x)
    parts = [
        f"<p class='kicker'>{sub}</p>",
        f'<h1 data-pagefind-meta="title">{e(j["title"])}</h1>',
        f"<p class='status-line'><strong>{e(f['status'])}</strong>"
        + (f" · last activity {e(_human(b['activity']))}" if b["activity"] else "")
        + f" · <a href='{e(j['url'])}' data-pagefind-ignore>Official bill page</a></p>",
        _track(f),
        grid or "",
        _contents_block(heads or []),
        _summary_block(j),
        "<div class='glance'>",
        _found_block(f, labels, bid),
        _action_block(f, j),
        "</div>",
        (
            "<h2 id='clauses'>The clauses, quoted</h2>"
            + _flag_groups(j["flags"], labels, clause_texts or {})
            if j["flags"]
            else ""
        ),
        _rights_block(f),
    ]
    if j["progress"]:
        rows = "".join(
            f"<tr><td class='nowrap'>{e(s['date'])}</td><td>{e(_event(s['event']))}</td>"
            f"<td>{e(_short(s['chamber']))}</td></tr>"
            for s in j["progress"]
        )
        parts.append(
            "<details class='section' id='progress'>"
            f"<summary><h2>Progress in Parliament</h2> <span class='count'>{_plural(len(j['progress']), 'stage')}</span></summary>"
            "<table><thead><tr><th scope='col'>Date</th><th scope='col'>Stage</th>"
            f"<th scope='col'>Chamber</th></tr></thead><tbody>{rows}</tbody></table>"
            "<p class='meta'><a href='{root}guide/#stages'>What the stages mean</a></p></details>"
        )
    links = [
        f"<a href='{e(v['url'])}'>Bill text ({e(_version_label(v['label']))})</a>"
        for v in j["versions"]
        if v["kind"] == "bill"
    ]
    links += [
        f"<a href='{e(v['url'])}'>Explanatory memorandum</a>"
        for v in j["versions"]
        if v["kind"] == "em"
    ][:1]
    if (
        amended
        and amended[2].counts()["changed"]
        + amended[2].counts()["added"]
        + amended[2].counts()["removed"]
    ):
        links.insert(
            0,
            f"<a href='{{root}}bills/{e(bid)}/changes/'><strong>What changed since it was introduced</strong></a>",
        )
    links.append(f"<a href='{{root}}api/bills/{e(bid)}.json'>Data (JSON)</a>")
    parts.append(
        "<section class='sources' data-pagefind-ignore><h2 id='sources'>Sources</h2>"
        f"<p>{' · '.join(links)}</p><p class='meta'>Cite as: {e(j['title'])} (bill ID {e(bid)}).</p></section>"
    )
    body = f"<article data-pagefind-body>{filters}{''.join(parts)}</article>"
    ctx.write(f"bills/{bid}/", j["title"], body, (j["summary"] or j["title"])[:200], "bills")


def _changes_page(ctx, b, first, last, cmp, labels):
    n = cmp.counts()
    who = _amendment_parties(b)
    parts = [
        f"<p class='kicker'><a href='{{root}}bills/{e(b['id'])}/'>{e(b['title'])}</a></p>",
        "<h1>What changed after this bill was introduced</h1>",
        (
            f"<p class='lede'>Compared: the {e(_version_label(first['label']))} text and the "
            f"{e(_version_label(last['label']))} text. {_plural(n['changed'], 'clause')} changed, "
            f"{n['added']} added, {n['removed']} removed.</p>"
        ),
    ]
    if who:
        items = "".join(f"<li>{e(d)}: {e(t)}</li>" for d, t in who)
        parts.append(
            "<h2>Amendments agreed in Parliament</h2>"
            "<p class='section-note'>From the bill's progress record. It shows whose amendments were "
            f"agreed, not which clause each one changed.</p><ul class='plain'>{items}</ul>"
        )
    for title, hits in (
        ("Clauses added that billwatch checks for", cmp.gained),
        ("Clauses removed that billwatch checks for", cmp.lost),
    ):
        if hits:
            items = "".join(
                f"<li><p class='flag-ref'><strong>{e(labels[h.rule].label if h.rule in labels else h.rule)}</strong> "
                f"· {e(h.ref)}</p><blockquote>{e(h.snippet)}</blockquote></li>"
                for h in hits
            )
            parts.append(f"<h2>{title} ({len(hits)})</h2><ul class='quotes'>{items}</ul>")
    parts.append(
        "<h2>Every changed clause</h2><p class='section-note'>"
        "<ins>Underlined text</ins> was added. <del>Struck-through text</del> was removed.</p>"
    )
    for c in cmp.changes:
        heading = re.sub(r"\s*\(new s [^)]*\)", "", c.heading)  # inserted-section noise
        kind = {"changed": "Changed", "added": "Added", "removed": "Removed"}[c.kind]
        parts.append(
            f"<section class='change'><h3><span class='tag'>{kind}</span> {e(c.ref)} {e(heading)}</h3>"
        )
        if c.kind == "changed":
            words = []
            for tag, text in diff_mod.words(c.old, c.new):
                words.append(
                    {"del": f"<del>{e(text)}</del>", "ins": f"<ins>{e(text)}</ins>"}.get(
                        tag, e(text)
                    )
                )
            parts.append(f"<p class='diff'>{' '.join(words)}</p>")
        else:
            text = c.new or c.old
            parts.append(f"<p class='diff'>{e(text[:600])}{'…' if len(text) > 600 else ''}</p>")
        parts.append("</section>")
    ctx.write(
        f"bills/{b['id']}/changes/", f"What changed: {b['title']}", "".join(parts), section="late"
    )


def _deadlines_page(ctx, deadlines, facts, others=()):
    body = f"""
<h1>Have your say</h1>
<p class="lede">These committees are asking the public for written views on a bill. Anyone can
send a <a href="{{root}}guide/#submission">submission</a>. The soonest date is first.</p>
{_deadline_list(deadlines, facts) if deadlines else _empty("No committee is asking for submissions on a bill now. New inquiries usually open when Parliament sits. Check again later, or follow the deadlines feed.")}
{_other_inquiries_block(others)}
<h2>How to make a submission</h2>
<ol>
  <li>Open the committee page from the list above. It says what the committee wants to know.</li>
  <li>Read the bill page on billwatch to find the clauses that matter to you.</li>
  <li>Write what you think, and why. Refer to clause numbers if you can.</li>
  <li>Send it before the closing date, as the committee page explains.</li>
</ol>
<p>Read the <a href="{SUBMISSION_GUIDE_URL}">Parliament's full guide to committees</a>.</p>
<p class="more"><a href="{{root}}feeds/deadlines.xml">Follow new deadlines (feed)</a> · <a href="{{root}}api/deadlines.json">Data (JSON)</a></p>
"""
    ctx.write(
        "deadlines/",
        "Have your say",
        body,
        "Committee inquiries into bills that accept submissions now.",
        "deadlines",
    )


def _amended_page(ctx, amended, bills, facts, labels):
    late = sorted(
        ((bid, a) for bid, a in amended.items() if a[2].gained),
        key=lambda x: (-len({h.rule for h in x[1][2].gained}), -len(x[1][2].gained)),
    )
    by_id = {b["id"]: b for b in bills}
    body = f"""
<h1>Changed late</h1>
<p class="lede">{len(amended)} bills changed after they were introduced. In {len(late)} of them,
the new text has clauses that the first text did not have. Late changes often get less attention.</p>
<p class="section-note">Some of these clauses only refer to other laws, or protect a right.
Open each bill and read the clauses.</p>
{_late_list(late, by_id, facts, labels) if late else _empty("No bill had these clauses added after it was introduced.")}
"""
    ctx.write("amended/", "Changed late", body, section="late")


def _flags_pages(ctx, bills, full, facts, labels):
    by_rule: dict[str, list[tuple[dict, int]]] = {r: [] for r in labels}
    for b in bills:
        for rule, n in facts[b["id"]]["powers"]:
            by_rule.setdefault(rule, []).append((b, n))
    rows = "".join(
        f"<tr><td><a href='{{root}}flags/{e(rid)}/'>{e(_cap(r.plain) or r.label)}</a></td>"
        f"<td>{e(r.why)}</td>"
        f"<td class='num'>{len(by_rule.get(rid, []))}</td></tr>"
        for rid, r in labels.items()
    )
    ctx.write(
        "flags/",
        "Powers billwatch checks for",
        "<h1>Powers billwatch checks for</h1>"
        "<p class='lede'>billwatch checks every clause of every bill for words linked to these powers. "
        "A match is a reason to read the clause, not a finding. The checks are public: "
        f"<a href='{SOURCE_URL}/blob/main/src/billwatch/rules.yaml'>rules.yaml</a>.</p>"
        "<table><thead><tr><th scope='col'>Kind of power</th><th scope='col'>Why it matters</th>"
        f"<th scope='col' class='num'>Bills</th></tr></thead><tbody>{rows}</tbody></table>",
        section="powers",
    )
    for rid, rule in labels.items():
        items = sorted(by_rule.get(rid, []), key=lambda x: (not facts[x[0]["id"]]["active"], -x[1]))
        rows = "".join(
            f"<tr><td><a href='{{root}}bills/{e(b['id'])}/'>{e(b['title'])}</a>"
            f"<br><span class='meta'>{e(facts[b['id']]['status'])}</span></td>"
            f"<td class='num'>{n}</td></tr>"
            for b, n in items
        )
        table = (
            "<table><thead><tr><th scope='col'>Bill</th><th scope='col' class='num'>Clauses</th></tr></thead>"
            f"<tbody>{rows}</tbody></table>"
            if items
            else _empty("No bill billwatch has read has this flag.")
        )
        ctx.write(
            f"flags/{rid}/",
            rule.label,
            f"<p class='kicker'><a href='{{root}}flags/'>Powers billwatch checks for</a></p>"
            f"<h1>{e(_cap(rule.plain) or rule.label)}</h1><p class='lede'>{e(rule.why)} "
            f"<span class='meta term'>Official term: {e(rule.label)}.</span> "
            f"{e(rule.why)}</p><p class='section-note'>Bills before Parliament first.</p>{table}",
            section="powers",
        )


def _guide_page(ctx):
    terms = [
        (
            "bill",
            "Bill",
            "A proposed law. It becomes law (an Act) only if both Houses pass it and the Governor-General signs it (royal assent).",
        ),
        ("act", "Act", "A bill that has become law."),
        (
            "houses",
            "House of Representatives and Senate",
            "The two Houses of Parliament. A bill must pass both. Bills that start in the House have IDs like r7454; bills that start in the Senate have IDs like s1532.",
        ),
        (
            "government-bill",
            "Government bill and private member's bill",
            "A government bill comes from a minister. A private member's bill comes from another member or senator; few of these become law.",
        ),
        (
            "clause",
            "Clause",
            "A numbered part of a bill, for example “cl 126”. When the bill becomes law, its clauses become sections.",
        ),
        (
            "schedule",
            "Schedule and item",
            "Many bills change other Acts. Those changes are in schedules, as numbered items, for example “Sch 2 item 1”.",
        ),
        (
            "em",
            "Explanatory memorandum (EM)",
            "A document from the people who wrote the bill. It explains what each part does and why.",
        ),
        (
            "soc",
            "Statement of Compatibility with Human Rights",
            "Part of the EM for government bills. The government must say which human rights the bill affects and why it thinks any limits are reasonable. billwatch counts the rights it says are limited.",
        ),
        (
            "stages",
            "Readings and stages",
            "First reading: the bill is introduced. Second reading: the main debate on the idea of the bill. Consideration in detail (House) or Committee of the Whole (Senate): changes are proposed. Third reading: the final vote in that House.",
        ),
        (
            "inquiry",
            "Committee inquiry",
            "A group of members or senators looks at a bill in detail. It can hold hearings and asks the public for submissions. Its report can lead to changes.",
        ),
        (
            "submission",
            "Submission",
            "Your written view sent to a committee. Anyone can make one. It can be short. The committee page says how to send it and by when.",
        ),
        (
            "assent",
            "Royal assent",
            "The Governor-General signs a bill that both Houses passed. It is then an Act.",
        ),
        (
            "check",
            "Clauses billwatch checks for (flags)",
            f"billwatch checks every clause for words linked to {len(ctx.labels)} kinds of power. A match means “read this clause”. It is not a legal finding, and some matches are clauses that protect a right.",
        ),
        (
            "score",
            "Score",
            "Used only to sort bills. It adds the weight of each check that matched and the number of rights the EM says are limited. It does not measure how bad a bill is.",
        ),
    ]
    glossary = "".join(f"<dt id='{tid}'>{e(t)}</dt><dd>{e(d)}</dd>" for tid, t, d in terms)
    body = f"""
<h1>How to read billwatch</h1>
<p class="lede">Each bill page answers six questions, in this order.</p>
<ol class="steps">
  <li><strong>What is this bill?</strong> The title, who brought it, and its status in plain words.</li>
  <li><strong>How far has it gone?</strong> The five-step track: introduced, debated, passed one House, passed Parliament, law.</li>
  <li><strong>What did billwatch find?</strong> The kinds of power, with the number of clauses for each.</li>
  <li><strong>How serious is it?</strong> The number of human rights that the government's own Statement of Compatibility says the bill limits.</li>
  <li><strong>What can I do?</strong> Make a submission if a committee is asking, or contact your MP and senators.</li>
  <li><strong>Where is the proof?</strong> Each flag quotes the clause, with its number, and links to the official bill.</li>
</ol>
<h2 id="flag">What a match means, and what it does not</h2>
<p>billwatch looks for words. A match on “warrants or approvals given by a minister” means a
clause uses words like that. The clause can give the power, limit it, or only refer to another
law. Read the quote, then read the clause in the bill. billwatch does not give legal advice and
does not take a political side.</p>
<h2>Words used on this site</h2>
<dl class="glossary">{glossary}</dl>
"""
    ctx.write(
        "guide/",
        "How to read billwatch",
        body,
        "How to read a billwatch bill page, and the words it uses.",
        "guide",
    )


def _updates_page(ctx, labels):
    powers = "".join(
        f"<li><a href='{{root}}feeds/powers/{e(rid)}.xml'>{e(_short_plain(r, cap=True))}</a></li>"
        for rid, r in labels.items()
    )
    body = f"""
<h1>Get updates</h1>
<p class="lede">Find out about new bills and deadlines without checking this site.</p>
<h2>How it works</h2>
<p>billwatch has feeds. A feed is a link that a feed reader app checks for you. When something
new appears, the app shows it. Free feed reader apps include
<a href="https://feedly.com/">Feedly</a>, <a href="https://www.inoreader.com/">Inoreader</a> and
<a href="https://netnewswire.com/">NetNewsWire</a>.</p>
<ol>
  <li>Open your feed reader app.</li>
  <li>Choose “add a feed” or “follow”.</li>
  <li>Paste the link of a feed from this page.</li>
</ol>
<h2>Feeds</h2>
<ul class="plain feeds">
  <li><a href="{{root}}feeds/deadlines.xml"><strong>Deadlines</strong></a>: when a committee asks for views on a bill.</li>
  <li><a href="{{root}}feeds/bills.xml"><strong>New and changed bills</strong></a>: every bill that is new or moves a stage.</li>
</ul>
<h2>Follow one kind of power</h2>
<p>Get only the bills with clauses about one kind of power.</p>
<ul class="plain feeds">{powers}</ul>
<p class="meta">The site updates twice a day. Feeds update at the same time.</p>
"""
    ctx.write(
        "updates/",
        "Get updates",
        body,
        "Follow new bills and deadlines with a feed reader.",
        "updates",
    )


def _about_page(ctx):
    visits = (
        "<h2>Visits</h2>\n<p>We count visits with Cloudflare Web Analytics. It sets no cookies. "
        "It does not follow you to other sites. We use the counts only to see which pages "
        "people read.</p>\n"
        if ctx.analytics
        else ""
    )
    body = f"""
<h1>About billwatch</h1>
<p class="lede">billwatch is a free, open-source tool. It reads the bills on the Parliament
website. It points to clauses that give new powers. It shows when committees ask for views.
Anyone can check how it works: the code, the checks and the data are
<a href="{SOURCE_URL}">public on GitHub</a>.</p>
<h2>Who runs it</h2>
<p>billwatch is an independent project. It is not affiliated with the Parliament of Australia,
the government, or any party. It does not give legal advice.</p>
<h2>How it is updated</h2>
<p>A scheduled job reads the Parliament website twice a day and rebuilds this site. The date of
the last update is at the bottom of every page.</p>
{visits}<h2>What it does not do</h2>
<ul>
  <li>It does not cover state or territory parliaments.</li>
  <li>It does not show which amendment changed which clause.</li>
  <li>It shows only current committee inquiries.</li>
  <li>Its checks look for words, so they miss powers written in other words.</li>
</ul>
<h2>Run your own copy</h2>
<p>Technical users can run billwatch on their own server. Keep it off any computer that holds
sensitive work, such as client files. The same goes for any tool you do not need. See the
<a href="{SOURCE_URL}/blob/main/docs/self-hosting.md">self-hosting guide</a>.</p>
<h2>For AI assistants and developers</h2>
<p>The same data is available as JSON: <a href="{{root}}api/bills.json">api/bills.json</a>,
<a href="{{root}}api/deadlines.json">api/deadlines.json</a>,
<a href="{{root}}api/amended.json">api/amended.json</a>, and one file per bill under
<code>api/bills/</code>. The fields are described in
<a href="{SOURCE_URL}/blob/main/AGENTS.md">AGENTS.md</a>.</p>
<h2>Copyright</h2>
<p>{ATTRIBUTION} The billwatch code is under the MIT licence. The fonts are Newsreader and
Atkinson Hyperlegible Next, under the SIL Open Font License.</p>
"""
    ctx.write("about/", "About billwatch", body, section="about")


def _search_page(ctx):
    if ctx.search:
        body = (
            "<h1>Search bills</h1>"
            "<p class='lede'>Search by bill name, topic or words in a clause. Use the filters to "
            "narrow by status, power or bill type.</p>"
            '<link rel="stylesheet" href="{root}pagefind/pagefind-ui.css">'
            '<div id="search" class="pagefind"></div>'
            "<noscript><p>Search needs JavaScript. You can also browse "
            "<a href='{root}bills/'>all bills</a>.</p></noscript>"
            '<script src="{root}pagefind/pagefind-ui.js"></script>'
            '<script src="{root}assets/search.js"></script>'
        )
    else:
        body = (
            "<h1>Search bills</h1><p>Search is not available in this copy of the site. "
            "Browse <a href='{root}bills/'>all bills</a>.</p>"
        )
    ctx.write("search/", "Search bills", body, section="search")


def _not_found(ctx):
    # Cloudflare Pages serves /404.html at any depth, so its links must be absolute.
    body = (
        "<h1>Page not found</h1><p class='lede'>This page does not exist, or the bill moved.</p>"
        + _search_form("hero").replace("{root}", "/")
        + "<p><a href='/'>Go to the home page</a></p>"
    )
    (ctx.out / "404.html").write_text(
        _external(_layout("/", "Page not found", body, "", ctx, "").replace("{root}", "/"))
    )


# ------------------------------------------------------------ feeds and API


def _feeds(ctx, bills, summary, deadlines, facts, labels):
    updated = ctx.now.strftime("%Y-%m-%dT%H:%M:%SZ")

    def bill_entry(b):
        f = facts[b["id"]]
        stage = (summary[b["id"]]["latest_stage"] or {}).get("event", "")
        kinds = "; ".join(_short_plain(labels[r]) for r, _ in f["powers"][:4] if r in labels)
        text = f"{f['status']}. " + (f"Clauses about: {kinds}. " if kinds else "") + DISCLAIMER
        link = f"{ctx.base_url}/bills/{b['id']}/"
        return (
            f"<entry><id>tag:billwatch,{b['activity']}:{b['id']}:{xml_escape(stage)}</id>"
            f"<title>{xml_escape(b['title'])}: {xml_escape(stage)}</title>"
            f'<link href="{xml_escape(link)}"/><updated>{b["activity"]}T00:00:00Z</updated>'
            f"<summary>{xml_escape(text)}</summary></entry>"
        )

    active = [b for b in bills if b["activity"]]
    _atom(
        ctx,
        "feeds/bills.xml",
        "billwatch: new and changed bills",
        "",
        updated,
        [bill_entry(b) for b in active[:60]],
    )
    for rid, rule in labels.items():
        with_rule = [b for b in active if any(r == rid for r, _ in facts[b["id"]]["powers"])]
        _atom(
            ctx,
            f"feeds/powers/{rid}.xml",
            f"billwatch: {_short_plain(rule)}",
            f"flags/{rid}/",
            updated,
            [bill_entry(b) for b in with_rule[:60]],
        )

    entries = []
    for d in deadlines:
        bills_ = ", ".join(f"{x['title']} ({x['id']})" for x in d["bills"] if x["title"])
        entries.append(
            f"<entry><id>tag:billwatch,{d['submissions_close'] or 'open'}:{xml_escape(d['url'] or d['title'])}</id>"
            f"<title>Submissions close {xml_escape(d['submissions_close'] or 'date not published')}: {xml_escape(d['title'])}</title>"
            f'<link href="{xml_escape(d["url"] or ctx.base_url)}"/><updated>{updated}</updated>'
            f"<summary>{xml_escape(f'{d["committee"]}. Bills: {bills_}. Reporting date: {d["reporting_date"] or "not published"}.')}</summary></entry>"
        )
    _atom(
        ctx,
        "feeds/deadlines.xml",
        "billwatch: submission deadlines",
        "deadlines/",
        updated,
        entries,
    )


def _atom(ctx, path, title, page, updated, entries):
    target = ctx.out / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>{xml_escape(title)}</title><id>{ctx.base_url}/{path}</id>"
        f'<link href="{ctx.base_url}/{page}"/><link rel="self" href="{ctx.base_url}/{path}"/>'
        f"<updated>{updated}</updated><author><name>billwatch</name></author>"
        f"<rights>Quoted material: Parliament of Australia website, CC BY-NC-ND 4.0.</rights>"
        + "".join(entries)
        + "</feed>\n"
    )


def _api(ctx, bills, summary, full, deadlines, amended, store):
    api = ctx.out / "api"
    (api / "bills").mkdir(parents=True)
    meta = {
        "generated": ctx.now.isoformat(timespec="seconds"),
        "disclaimer": DISCLAIMER,
        "attribution": "Parliament of Australia website, CC BY-NC-ND 4.0",
    }
    _json(
        api / "bills.json",
        {**meta, "count": len(bills), "bills": [summary[b["id"]] for b in bills]},
    )
    _json(api / "deadlines.json", {**meta, "count": len(deadlines), "inquiries": deadlines})
    gained = []
    for bid, (first, last, cmp) in amended.items():
        if cmp.gained:
            gained.append(
                {
                    **summary[bid],
                    "from": first["label"],
                    "to": last["label"],
                    "flags_gained": [_hit(h) for h in cmp.gained],
                    "flags_lost": [_hit(h) for h in cmp.lost],
                }
            )
    _json(api / "amended.json", {**meta, "amended_bills": len(amended), "bills": gained})
    for b in bills:
        j = dict(full[b["id"]])
        j.pop("unread", None)  # read state belongs to one user, not the public site
        _json(api / "bills" / f"{b['id']}.json", {**meta, **j})


def _sitemap(ctx):
    urls = "".join(f"<url><loc>{xml_escape(ctx.base_url + '/' + p)}</loc></url>" for p in ctx.pages)
    (ctx.out / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n'
    )


def _run_pagefind(out: Path) -> bool:
    """Index the bill pages for search. Needs the `site` extra (pagefind[bin])."""
    try:
        subprocess.run(
            [sys.executable, "-m", "pagefind", "--site", str(out)],
            check=True,
            capture_output=True,
            text=True,
        )
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False


# ---------------------------------------------------------------- fragments


def _search_form(variant: str) -> str:
    label_cls = "" if variant == "hero" else " class='visually-hidden'"
    return (
        f'<form class="search search-{variant}" action="{{root}}search/" method="get" role="search">'
        f"<label for='q-{variant}'{label_cls}>Search bills</label>"
        f'<div class="search-row"><input id="q-{variant}" name="q" type="search" '
        'placeholder="Bill name, topic, or words in a clause" autocomplete="off">'
        '<button type="submit">Search</button></div></form>'
    )


def _empty(message: str) -> str:
    return f"<p class='empty'>{e(message)}</p>"


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _bill_rows(bills, facts, labels, rail_kind: str = "powers") -> str:
    """Bill rows with a left column: the number of kinds of power, or the date introduced."""
    rows = []
    for b in bills:
        f = facts[b["id"]]
        n = len(f["powers"])
        first = (b["progress"] or [{}])[0].get("date")
        if rail_kind == "date" and first:
            d = datetime.strptime(first, "%d %b %Y")
            rail = (
                f"<p class='rail'><span class='big'>{d.day} {d:%b}</span>"
                "<span class='small'>introduced</span></p>"
            )
        elif n:
            label = "kind of power" if n == 1 else "kinds of power"
            rail = f"<p class='rail'><span class='big'>{n}</span><span class='small'>{label}</span></p>"
        else:
            rail = "<p class='rail none'><span class='big'>–</span><span class='small'>none found</span></p>"
        bits = [e(f["status"])]
        if rail_kind == "date" and n:
            bits.append(_plural(n, "kind of power", "kinds of power"))
        if f["limited"]:
            bits.append(f"limits {_plural(len(f['limited']), 'right')}")
        if f["inquiry"]:
            bits.append("<span class='tag urgent'>Open for submissions</span>")
        rows.append(
            f"<li>{rail}<div><a class='title' href='{{root}}bills/{e(b['id'])}/'>{e(b['title'])}</a>"
            f"<p class='meta'>{' · '.join(bits)}</p></div></li>"
        )
    return f"<ul class='bills rows'>{''.join(rows)}</ul>"


def _deadline_list(deadlines, facts, compact: bool = False) -> str:
    rows = []
    for d in deadlines:
        left = d["days_left"]
        if d["submissions_close"]:
            dt = datetime.fromisoformat(d["submissions_close"])
            date = f"<span class='day'>{dt.day} {dt:%b}</span><span class='year'>{dt:%Y}</span>"
        else:
            date = "<span class='day'>Open</span><span class='year'>no date</span>"
        soon = (
            "<span class='tag urgent'>Closing soon</span> "
            if left is not None and left <= 14
            else ""
        )
        left_text = f"{_plural(left, 'day')} left" if left is not None else e(d["status"])
        bills = "".join(
            f"<a class='title' href='{{root}}bills/{e(x['id'])}/'>{e(x['title'] or x['id'])}</a>"
            for x in d["bills"]
        )
        committee = "" if compact else f" · <span class='committee'>{e(d['committee'])}</span>"
        rows.append(
            f"<li><p class='date'>{date}</p><div>{bills}"
            f"<p class='meta'>{soon}{left_text}{committee} · "
            f"<a href='{e(d['url'])}'>Make a submission</a></p></div></li>"
        )
    return f"<ul class='deadlines'>{''.join(rows)}</ul>"


def _other_inquiries_block(others) -> str:
    if not others:
        return ""
    rows = []
    for d in others:
        dt = datetime.fromisoformat(d["submissions_close"])
        rows.append(
            f"<li><p class='date'><span class='day'>{dt.day} {dt:%b}</span><span class='year'>{dt:%Y}</span></p>"
            f"<div><a class='title' href='{e(d['url'])}'>{e(d['title'])}</a>"
            f"<p class='meta'>{_plural(d['days_left'], 'day')} left · <span class='committee'>{e(d['committee'])}</span></p></div></li>"
        )
    return (
        "<h2>Other open inquiries</h2><p class='section-note'>These inquiries are open for views. "
        "They are about a topic, or billwatch could not link them to a bill.</p>"
        f"<ul class='deadlines'>{''.join(rows)}</ul>"
    )


def _late_list(late, by_id, facts, labels) -> str:
    rows = []
    for bid, (_first, _last, cmp) in late:
        b = by_id.get(bid)
        if not b:
            continue
        rules = list(dict.fromkeys(h.rule for h in cmp.gained))
        names = "; ".join(_short_plain(labels[r]) for r in rules[:1] if r in labels)
        more = f" (+{len(rules) - 1} more)" if len(rules) > 1 else ""
        rows.append(
            f"<li><p class='rail'><span class='big'>+{len(rules)}</span><span class='small'>added late</span></p>"
            f"<div><a class='title' href='{{root}}bills/{e(bid)}/changes/'>{e(b['title'])}</a>"
            f"<p class='meta'>{e(facts[bid]['status'])} · added clauses about {e(names)}{more}</p></div></li>"
        )
    return f"<ul class='bills rows'>{''.join(rows)}</ul>"


def _track(f: dict) -> str:
    step = f["step"]
    items = []
    for i, name in enumerate(_STEPS, 1):
        state = "done" if i < step else "current" if i == step else "todo"
        current = ' aria-current="step"' if i == step else ""
        items.append(f"<li class='{state}'{current}><span>{e(name)}</span></li>")
    note = ""
    if f["stopped"]:
        note = f"<p class='track-note'>This bill is not going ahead. It stopped at: {e(_STEPS[step - 1])}.</p>"
    cls = "track stopped" if f["stopped"] else "track"
    return (
        f"<ol class='{cls}' aria-label='How far this bill has gone: step {step} of 5, {e(_STEPS[step - 1])}'>"
        f"{''.join(items)}</ol>{note}"
    )


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _short_plain(rule, cap: bool = False) -> str:
    """The rule's plain phrase without the bracketed official term."""
    text = re.sub(r"\s*\([^)]*\)", "", rule.plain or rule.label.lower()).strip()
    return _cap(text) if cap else text


_EXT_LINK = re.compile(r"<a ([^>]*?href=['\"]https?://[^'\"]*['\"][^>]*)>(.*?)</a>", re.DOTALL)


def _external(page: str) -> str:
    """Open links to other sites in a new tab, and say so (WCAG G201)."""

    def sub(m: re.Match) -> str:
        attrs, text = m.group(1), m.group(2)
        if "target=" in attrs:
            return m.group(0)
        return (
            f"<a {attrs} target='_blank' rel='noopener noreferrer'>{text}"
            "<span class='ext' aria-hidden='true'>↗</span>"
            "<span class='visually-hidden' data-pagefind-ignore> (opens in a new tab)</span></a>"
        )

    return _EXT_LINK.sub(sub, page)


def _committee(name: str | None) -> str:
    """APH sometimes gives a committee name without the word "Committee"."""
    name = (name or "").strip() or "committee"
    return name if name.lower().endswith("committee") else f"{name} committee"


def _found_block(f: dict, labels: dict, bid: str) -> str:
    # Ranked bars: largest clause count first, one hue, the count as text beside each bar.
    powers = sorted(f["powers"], key=lambda p: -p[1])
    total = sum(n for _, n in powers)
    if powers:
        lead = (
            f"<strong>{_plural(len(powers), 'kind of power', 'kinds of power')}</strong>, "
            f"in {_plural(total, 'clause')}."
        )
    else:
        lead = "No clauses matched billwatch's checks."
    biggest = max((n for _, n in powers), default=1)

    def row(r, n):
        name = e(_short_plain(labels[r], cap=True)) if r in labels else e(r)
        width = max(4, round(100 * n / biggest))
        return (
            f"<li><a href='#flag-{e(r)}'><span class='bar-name'>{name}</span>"
            f"<span class='bar-track' aria-hidden='true'><span class='bar' style='width:{width}%'></span></span>"
            f"<span class='bar-n'>{_plural(n, 'clause')}</span></a></li>"
        )

    top, rest = powers[:5], powers[5:]
    listing = ""
    if top:
        listing = f"<ul class='bars'>{''.join(row(r, n) for r, n in top)}</ul>"
    if rest:
        listing += (
            f"<details class='more-powers'><summary>Show {len(rest)} more</summary>"
            f"<ul class='bars'>{''.join(row(r, n) for r, n in rest)}</ul></details>"
        )
    rights = ""
    if f["limited"]:
        who = (
            "The government says"
            if f["kind"].startswith("Government")
            else "The bill's statement says"
        )
        shown = f["limited"][:6]
        tags = "".join(f"<li>{e(_RIGHT_PLAIN.get(r, r))}</li>" for r in shown)
        more = (
            f"<li class='more-tag'><a href='#rights'>+{len(f['limited']) - 6} more</a></li>"
            if len(f["limited"]) > 6
            else ""
        )
        rights = (
            f"<p class='rights-lead'>{who} it limits <strong>{_plural(len(f['limited']), 'human right')}</strong>:</p>"
            f"<ul class='tags'>{tags}{more}</ul>"
        )
    return (
        "<section class='found-block' aria-labelledby='h-found'>"
        "<h2 id='h-found'>What billwatch found <a class='help' href='{root}guide/#flag' "
        "aria-label='What this means'>?</a></h2>"
        f"<p class='facts'>{lead}</p>{listing}{rights}"
        "</section>"
    )


def _action_block(f: dict, j: dict) -> str:
    inq = f["inquiry"]
    if inq:
        when = f"by {e(_human(inq['submissions_close']))}" if inq["submissions_close"] else "now"
        left = inq["days_left"]
        main = (
            f"<a class='button' href='{e(inq['url'])}'>Have your say {when}</a>"
            f"<p class='meta'>{_plural(left, 'day') + ' left. ' if left is not None else ''}"
            f"The <span class='committee'>{e(_committee(inq['committee']))}</span> is asking for public views. "
            "<a href='{root}guide/#submission'>What is a submission?</a></p>"
        )
        second = f"<p>Or <a href='{FIND_MEMBER_URL}'>contact your MP and senators</a>.</p>"
    elif f["active"]:
        main = f"<a class='button' href='{FIND_MEMBER_URL}'>Contact your MP and senators</a>"
        second = "<p class='meta'>Find them by postcode on the Parliament website. No committee is asking for views on this bill now.</p>"
    elif f["law"]:
        main = "<p><strong>This bill is now law.</strong></p>"
        second = f"<p class='meta'>You can still <a href='{FIND_MEMBER_URL}'>write to your MP and senators</a> about it.</p>"
    else:
        main = "<p><strong>This bill is not going ahead.</strong></p>"
        second = "<p class='meta'>billwatch keeps it as a record.</p>"
    return (
        "<aside class='act' aria-labelledby='h-act' data-pagefind-ignore>"
        f"<h2 id='h-act'>What you can do</h2>{main}{second}</aside>"
    )


def _facts_grid(facts: list[tuple[str, str]]) -> str:
    if not facts:
        return ""
    cells = "".join(f"<div><dt>{e(k)}</dt><dd>{v}</dd></div>" for k, v in facts)
    return f"<dl class='facts-grid' aria-label='Key facts'>{cells}</dl>"


def _contents_block(heads: list[dict]) -> str:
    """The bill's own descriptive headings: what each Part or Schedule is about."""
    if not any(not h["generic"] for h in heads):
        return ""
    items, in_schedule = [], False
    for h in heads:
        in_schedule = in_schedule or h["kind"] == "Schedule"
        if h["generic"]:
            continue
        sub = " class='sub'" if in_schedule and h["kind"] == "Part" else ""
        items.append(
            f"<li{sub}><span class='num'>{e(h['kind'])} {e(h['num'])}</span> "
            f"<span class='official-list'>{e(h['title'])}</span></li>"
        )
    return (
        "<section class='contents' aria-labelledby='contents'>"
        "<h2 id='contents'>What's in it</h2>"
        "<p class='section-note'>The bill's own headings, quoted.</p>"
        f"<ul class='contents-list'>{''.join(items)}</ul></section>"
    )


def _summary_block(j: dict) -> str:
    if not j["summary"]:
        return (
            "<p class='meta' id='summary'>The Parliament website has not published a summary "
            "for this bill yet.</p>"
        )
    return (
        "<details class='official-summary' id='summary'><summary>Official summary</summary>"
        f"<p class='official'>{e(j['summary'])}</p></details>"
    )


def _rights_block(f: dict) -> str:
    head = "<h2 id='rights'>Human rights</h2>"
    link = "<a href='{root}guide/#soc'>What is a Statement of Compatibility?</a>"
    if not f["has_soc"]:
        return f"{head}<p>billwatch found no Statement of Compatibility for this bill. {link}</p>"
    if not f["rights"]:
        return f"{head}<p>The bill's Statement of Compatibility says it does not affect any human rights. {link}</p>"
    limited = f["limited"]
    who = "The government's" if f["kind"].startswith("Government") else "The bill's"
    lead = (
        f"{who} Statement of Compatibility says the bill limits {len(limited)} of the "
        f"{_plural(len(f['rights']), 'human right')} it names."
    )
    items = "".join(
        f"<li>{_right_html(r['name'])}: {'limits' if r['limited'] else 'affects'} "
        f"<span class='meta'>({_plural(r['mentions'], 'mention')})</span></li>"
        for r in sorted(f["rights"], key=lambda r: (not r["limited"], -r["mentions"]))
    )
    return (
        f"{head}<p>{e(lead)} {link}</p>"
        f"<details><summary>Show the rights</summary><ul class='plain'>{items}</ul></details>"
    )


def _clause_html(text: str) -> str:
    """Clause text, unchanged, with a line break before each subsection like "(2)"."""
    out = e(text)
    out = re.sub(r"\s(\(\d+[A-Z]?\))\s", r"<br><br>\1 ", out)
    return re.sub(r"\s(\([a-z]{1,4}\))\s", r"<br>\1 ", out)


def _flag_groups(flags, labels, clause_texts=None) -> str:
    clause_texts = clause_texts or {}
    groups: dict[str, list[dict]] = {}
    for fl in flags:
        groups.setdefault(fl["rule"], []).append(fl)
    out = []
    for rid, fs in groups.items():
        rule = labels.get(rid)
        plain = rule.plain if rule and rule.plain else fs[0]["label"].lower()
        quotes = "".join(
            f"<li><p class='flag-ref'><strong>{e(fl['ref'])}</strong> {e(re.sub(r'\s*\(new s [^)]*\)', '', fl['heading']))}</p>"
            f"<blockquote>{e(fl['quote'])}</blockquote>"
            + (
                f"<details class='full'><summary>Show the full clause</summary>"
                f"<div class='clause'>{_clause_html(clause_texts[fl['ref']])}</div></details>"
                if fl["ref"] in clause_texts
                else ""
            )
            + "</li>"
            for fl in fs[:QUOTES_PER_RULE]
        )
        also = ""
        if len(fs) > QUOTES_PER_RULE:
            also = f"<p class='meta'>Also: {e(', '.join(fl['ref'] for fl in fs[QUOTES_PER_RULE:]))}</p>"
        out.append(
            f"<details class='flag' id='flag-{e(rid)}'><summary><span class='flag-name'>{e(_short_plain(rule, cap=True) if rule else _cap(plain))}</span> "
            f"<span class='count'>{_plural(len(fs), 'clause')}</span></summary>"
            f"<p class='why'>{e(fs[0]['why'])} <span class='meta term'>Official term: {e(fs[0]['label'])}.</span> "
            f"<a href='{{root}}flags/{e(rid)}/' data-pagefind-ignore>Other bills</a></p>"
            f"<ul class='quotes'>{quotes}</ul>{also}</details>"
        )
    return "<div class='flags'>" + "".join(out) + "</div>"


def _pagefind_filters(b: dict, f: dict, labels: dict) -> str:
    """Hidden filter tags for the search page (Pagefind inline filter syntax)."""
    tags = [
        ("Status", f["status"]),
        ("Bill type", f["kind"]),
        ("Open for submissions", "Yes" if f["inquiry"] else "No"),
    ]
    tags += [
        ("Kind of power", _short_plain(labels[r], cap=True)) for r, _ in f["powers"] if r in labels
    ]
    return "".join(f'<span data-pagefind-filter="{e(k)}:{e(v)}"></span>' for k, v in tags)


def _event(text: str) -> str:
    """Tidy stage text: the assent row is split over several lines on the APH page."""
    if re.fullmatch(r"\d{4}", text.strip()):
        return "Royal assent (became law)"
    if m := re.match(r"Assent Act no:? (\d+) Year:? (\d{4})", text):
        return f"Royal assent: Act No. {m.group(1)} of {m.group(2)}"
    return text


def _amendment_parties(b: dict) -> list[tuple[str, str]]:
    """Stage rows that say whose amendments were agreed, e.g. "6 Government agreed to"."""
    out = []
    for s in b["progress"] or []:
        ev = s["event"]
        if "agreed to" in ev and re.search(r"\b\d+\s+[A-Z]", ev):
            text = ev.split("Amendment details:")[-1].strip(" :")
            text = re.sub(r"^Third reading agreed to:?\s*", "", text)
            out.append((s["date"], f"amendments agreed ({text.removesuffix(' agreed to')})"))
    return out


_NAV = (
    ("deadlines", "Have your say", "deadlines/"),
    ("bills", "Bills", "bills/"),
    ("late", "Changed late", "amended/"),
    ("powers", "Powers", "flags/"),
    ("guide", "How to read this", "guide/"),
    ("about", "About", "about/"),
    ("updates", "Get updates", "updates/"),
)


def _layout(root, title, body, description, ctx, section) -> str:
    updated = f"{ctx.now.day} {ctx.now:%B %Y, %H:%M} UTC"  # no "%-d": not on Windows
    nav = "".join(
        f'<a href="{{root}}{href}"{" aria-current=page" if key == section else ""}>{label}</a>'
        for key, label, href in _NAV
    )
    header_search = "" if section in ("search", "home") else _search_form("header")
    stats = (
        f"\n<script defer src='{CF_BEACON_SRC}' data-cf-beacon='{{\"token\": \"{ctx.analytics}\"}}'></script>"
        if ctx.analytics and ctx.analytics != "auto"
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}{"" if title == "billwatch" else " · billwatch"}</title>
<meta name="description" content="{e(description or "Read what new laws do, and when you can have your say.")}">
<meta name="color-scheme" content="light dark">
<link rel="preload" href="{{root}}assets/fonts/newsreader.woff2" as="font" type="font/woff2" crossorigin>
<link rel="preload" href="{{root}}assets/fonts/atkinson.woff2" as="font" type="font/woff2" crossorigin>
<link rel="stylesheet" href="{{root}}assets/style.css">
<script src="{{root}}assets/site.js" defer></script>{stats}
<link rel="alternate" type="application/atom+xml" title="Bill activity" href="{{root}}feeds/bills.xml">
<link rel="alternate" type="application/atom+xml" title="Submission deadlines" href="{{root}}feeds/deadlines.xml">
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header class="site">
  <div class="masthead">
    <a class="brand" href="{{root}}./"><span class="wordmark">billwatch</span><span class="tagline">Bills in the Parliament of Australia</span></a>
    {header_search}
  </div>
  <nav aria-label="Main">{nav}</nav>
</header>
<main id="main">
{body}
</main>
<footer class="site">
  <p><strong>{e(DISCLAIMER)}</strong> billwatch does not give legal advice and does not take a political side.</p>
  <p>{ATTRIBUTION} billwatch is not part of the Parliament.</p>
  <p>Updated {e(updated)} · <a href="{{root}}guide/">How to read this</a> · <a href="{{root}}about/">About</a> · <a href="{SOURCE_URL}">Source code (MIT)</a></p>
</footer>
</body>
</html>
"""


def _json(path: Path, obj) -> None:
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str))


def _hit(h) -> dict:
    return {
        "rule": h.rule,
        "ref": h.ref,
        "heading": h.heading,
        "location": h.location,
        "quote": h.snippet,
    }


def _short(chamber: str | None) -> str:
    return {"House of Representatives": "House"}.get(chamber or "", chamber or "")


def _version_label(label: str) -> str:
    names = {
        "first-reps": "first reading (House)",
        "first-senate": "first reading (Senate)",
        "third-reps": "third reading (House)",
        "third-senate": "third reading (Senate)",
        "aspassed": "as passed",
    }
    return names.get(label, label)


def _human(iso: str | None) -> str:
    if not iso:
        return "–"
    d = datetime.fromisoformat(iso)
    return f"{d.day} {d:%B %Y}"


# -------------------------------------------------------------------- static


def _headers(analytics: str | None) -> str:
    """The _headers file. With analytics, the beacon may load and send its counts."""
    if not analytics:
        return _HEADERS
    return _HEADERS.replace(
        "script-src 'self'", "script-src 'self' https://static.cloudflareinsights.com"
    ).replace("connect-src 'self'", "connect-src 'self' https://cloudflareinsights.com")


_HEADERS = """/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=(), interest-cohort=()
  Content-Security-Policy: default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'

/assets/fonts/*
  Cache-Control: public, max-age=31536000, immutable

/api/*
  Access-Control-Allow-Origin: *
  Content-Type: application/json; charset=utf-8
"""

# Pagefind UI, with the query from ?q= (the header search form) and plain labels.
_SEARCH_JS = """window.addEventListener("DOMContentLoaded", function () {
  if (!window.PagefindUI) return;
  var ui = new PagefindUI({
    element: "#search",
    showSubResults: true,
    showImages: false,
    resetStyles: false,
    autofocus: true,
    translations: {
      placeholder: "Bill name, topic, or words in a clause",
      zero_results: "No bills match [SEARCH_TERM]. Try fewer or simpler words.",
      filters_label: "Narrow the results"
    }
  });
  var q = new URLSearchParams(window.location.search).get("q");
  if (q) ui.triggerSearch(q);
});
"""

# Open a folded section when a link or the address points to it (e.g. #flag-immunity).
_SITE_JS = """(function () {
  function openTarget() {
    var id = decodeURIComponent(window.location.hash.slice(1));
    if (!id) return;
    var el = document.getElementById(id);
    if (el && el.tagName === "DETAILS") { el.open = true; el.scrollIntoView(); }
  }
  window.addEventListener("hashchange", openTarget);
  document.addEventListener("DOMContentLoaded", openTarget);
})();
"""

_CSS = """
/* billwatch: editorial record. Design context: .impeccable.md */
@font-face { font-family: "Newsreader"; src: url("fonts/newsreader.woff2") format("woff2");
  font-weight: 200 800; font-style: normal; font-display: swap; }
@font-face { font-family: "Newsreader"; src: url("fonts/newsreader-italic.woff2") format("woff2");
  font-weight: 200 800; font-style: italic; font-display: swap; }
@font-face { font-family: "Atkinson Hyperlegible Next"; src: url("fonts/atkinson.woff2") format("woff2");
  font-weight: 200 800; font-style: normal; font-display: swap; }
@font-face { font-family: "Atkinson Hyperlegible Next"; src: url("fonts/atkinson-italic.woff2") format("woff2");
  font-weight: 200 800; font-style: italic; font-display: swap; }

:root {
  color-scheme: light dark;
  --serif: "Newsreader", Georgia, "Times New Roman", serif;
  --sans: "Atkinson Hyperlegible Next", "Segoe UI", system-ui, sans-serif;
  --paper: oklch(97.6% 0.008 80);
  --paper-2: oklch(94.2% 0.013 80);
  --ink: oklch(24% 0.014 60);
  --ink-2: oklch(43% 0.014 60);
  --rule: oklch(84% 0.014 70);
  --rule-strong: oklch(30% 0.014 60);
  --accent: oklch(42% 0.11 255);
  --accent-hover: oklch(34% 0.12 255);
  --on-accent: oklch(98% 0.005 80);
  --urgent: oklch(44% 0.15 27);
  --urgent-bg: oklch(93% 0.035 27);
  --ins: oklch(90% 0.06 145);
  --del: oklch(90% 0.05 27);
  --space: 1.5rem;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: oklch(19% 0.01 60);
    --paper-2: oklch(23.5% 0.012 60);
    --ink: oklch(92% 0.01 80);
    --ink-2: oklch(76% 0.012 80);
    --rule: oklch(35% 0.012 60);
    --rule-strong: oklch(80% 0.01 80);
    --accent: oklch(80% 0.085 255);
    --accent-hover: oklch(87% 0.07 255);
    --on-accent: oklch(19% 0.01 60);
    --urgent: oklch(78% 0.11 27);
    --urgent-bg: oklch(30% 0.06 27);
    --ins: oklch(36% 0.07 145);
    --del: oklch(36% 0.07 27);
  }
}

* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--paper); color: var(--ink);
  font: 1.0625rem/1.6 var(--sans); font-optical-sizing: auto; }
@media (prefers-color-scheme: dark) { body { line-height: 1.68; } }

a { color: var(--accent); text-decoration-thickness: 1px; text-underline-offset: 0.18em; }
a:hover { color: var(--accent-hover); text-decoration-thickness: 2px; }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; border-radius: 2px; }
.skip { position: absolute; left: 0.75rem; top: -3rem; background: var(--ink); color: var(--paper);
  padding: 0.5rem 0.75rem; z-index: 10; }
.skip:focus { top: 0.75rem; }
.visually-hidden { position: absolute !important; width: 1px; height: 1px; overflow: hidden;
  clip: rect(0 0 0 0); white-space: nowrap; }

/* Page frame */
header.site, main, footer.site { width: min(100% - 2.5rem, 72rem); margin-inline: auto; }
header.site { padding-top: 1.25rem; border-bottom: 1px solid var(--rule-strong); }
.masthead { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
  gap: 0.75rem 2rem; }
.brand { text-decoration: none; color: var(--ink); display: flex; align-items: baseline;
  flex-wrap: wrap; gap: 0.25rem 0.75rem; }
.brand:hover { color: var(--ink); }
.wordmark { font: 700 1.75rem/1 var(--serif); letter-spacing: -0.02em; }
.tagline { font-size: 0.875rem; color: var(--ink-2); }
header.site nav { display: flex; flex-wrap: wrap; gap: 0.25rem 1.5rem; padding: 0.9rem 0 0.6rem; }
header.site nav a { color: var(--ink); text-decoration: none; font-weight: 600; font-size: 0.95rem;
  padding-bottom: 0.3rem; border-bottom: 2px solid transparent; }
header.site nav a:hover { border-bottom-color: var(--rule); }
header.site nav a[aria-current] { border-bottom-color: var(--accent); }
main { padding-block: 2rem 4rem; }
footer.site { border-top: 1px solid var(--rule-strong); padding-block: 1.5rem 3rem;
  font-size: 0.875rem; color: var(--ink-2); }
footer.site p { max-width: 72ch; margin: 0 0 0.6rem; }

/* Type */
h1, h2 { font-family: var(--serif); font-weight: 600; color: var(--ink); letter-spacing: -0.01em; }
h1 { font-size: clamp(2rem, 1.4rem + 2.4vw, 3rem); line-height: 1.12; margin: 0.25rem 0 1rem;
  max-width: 24ch; text-wrap: balance; }
article h1 { max-width: 30ch; }
h2 { font-size: 1.6rem; line-height: 1.25; margin: 3rem 0 0.75rem; padding-top: 0.9rem;
  border-top: 1px solid var(--rule); }
h3 { font-size: 1.1rem; line-height: 1.35; margin: 1.75rem 0 0.35rem; }
p, li, dd { max-width: 70ch; }
.lede { font-family: var(--serif); font-size: 1.3rem; line-height: 1.45; margin: 0 0 1rem; }
.kicker { text-transform: uppercase; letter-spacing: 0.08em; font-size: 0.8rem; font-weight: 700;
  color: var(--ink-2); margin: 0; }
.kicker a { color: inherit; }
.meta, .section-note { color: var(--ink-2); font-size: 0.925rem; }
.section-note { margin-top: -0.25rem; }
.more { margin-top: 1rem; font-weight: 600; }
.empty { font-style: italic; color: var(--ink-2); }
code { font-size: 0.9em; background: var(--paper-2); padding: 0.05em 0.3em; border-radius: 3px; }

/* Home */
.hero { padding: 1rem 0 0.5rem; }
.hero h1 { max-width: 22ch; }
.hero .lede { max-width: 58ch; }
.examples { color: var(--ink-2); font-size: 0.95rem; }
.examples a { margin-right: 0.85rem; white-space: nowrap; }
.howto ol { padding-left: 1.25rem; }
.howto li { margin-bottom: 0.6rem; }

/* Search */
.search label { display: block; font-weight: 700; margin-bottom: 0.4rem; }
.search-row { display: flex; }
.search input { flex: 1; min-width: 0; font: inherit; color: var(--ink); background: var(--paper);
  border: 2px solid var(--rule-strong); border-right: 0; border-radius: 4px 0 0 4px; padding: 0.5rem 0.75rem; }
.search input::placeholder { color: var(--ink-2); }
.search button { font: 700 1rem var(--sans); color: var(--on-accent); background: var(--accent);
  border: 2px solid var(--accent); border-radius: 0 4px 4px 0; padding: 0.5rem 1rem; cursor: pointer; }
.search button:hover { background: var(--accent-hover); border-color: var(--accent-hover); }
.search-hero { margin: 1.5rem 0 0.75rem; max-width: 40rem; }
.search-hero input, .search-hero button { font-size: 1.15rem; padding: 0.75rem 1rem; }
.search-header { flex: 0 1 22rem; }
.search-header input { padding: 0.35rem 0.6rem; font-size: 0.95rem; }
.search-header button { padding: 0.35rem 0.8rem; font-size: 0.95rem; }

/* Lists of bills */
ul.bills, ul.deadlines, ul.quotes, ul.plain, ul.found-list { list-style: none; padding: 0; margin: 0; }
ul.bills > li { padding: 1rem 0; border-bottom: 1px solid var(--rule); }
ul.bills > li:first-child { border-top: 1px solid var(--rule); }
a.title { font: 600 1.2rem/1.3 var(--serif); text-decoration: none; color: var(--ink); }
a.title:hover { color: var(--accent); text-decoration: underline; }
ul.bills .meta { margin: 0.25rem 0 0.2rem; }
ul.bills .found { margin: 0; }

ul.deadlines > li { display: grid; grid-template-columns: 6.5rem 1fr; gap: 1.25rem;
  padding: 1rem 0; border-bottom: 1px solid var(--rule); }
ul.deadlines > li:first-child { border-top: 1px solid var(--rule); }
.date { margin: 0; display: flex; flex-direction: column; font-family: var(--serif); }
.date .day { font-size: 1.6rem; font-weight: 700; line-height: 1.1; }
.date .year { color: var(--ink-2); font-size: 0.95rem; }
ul.deadlines .meta, ul.deadlines p { margin: 0.25rem 0 0; }
ul.deadlines a.title { display: block; }
.tag { display: inline-block; font: 700 0.72rem/1.4 var(--sans); text-transform: uppercase;
  letter-spacing: 0.06em; padding: 0.05rem 0.4rem; border: 1px solid currentColor; border-radius: 3px;
  vertical-align: 0.1em; }
.tag.urgent { color: var(--urgent); background: var(--urgent-bg); }

/* Bill page */
.status-line { font-size: 1.05rem; margin: 0 0 1.25rem; }
.track { list-style: none; display: grid; grid-template-columns: repeat(5, 1fr); gap: 0;
  padding: 0; margin: 0 0 0.5rem; counter-reset: step; }
.track li { position: relative; padding-top: 1.6rem; font-size: 0.9rem; color: var(--ink-2); }
.track li::before { content: ""; position: absolute; top: 0.35rem; left: 0; right: 0; height: 2px;
  background: var(--rule); }
.track li::after { content: ""; position: absolute; top: 0; left: 0; width: 0.75rem; height: 0.75rem;
  border-radius: 50%; border: 2px solid var(--rule); background: var(--paper); }
.track li.done::before, .track li.current::before { background: var(--ink); }
.track li.done::after { background: var(--ink); border-color: var(--ink); }
.track li.current { color: var(--ink); font-weight: 700; }
.track li.current::after { border-color: var(--accent); background: var(--accent);
  box-shadow: 0 0 0 3px var(--paper), 0 0 0 5px var(--accent); }
.track li span { display: block; padding-right: 0.5rem; }
.track.stopped li.current::after { background: var(--paper); border-color: var(--ink-2); box-shadow: none; }
.track-note { color: var(--ink-2); margin-top: 0; }

.glance { display: grid; gap: 0 3rem; margin-top: 1.5rem; }
@media (min-width: 56rem) { .glance { grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); } }
.found-list li { padding: 0.45rem 0; border-bottom: 1px solid var(--rule); }
.found-list li:last-child { border-bottom: 0; }
.found-list a { font-weight: 700; }
.act { background: var(--paper-2); padding: 0.25rem 1.5rem 1rem; margin-top: 1.5rem; align-self: start; }
.act h2 { border-top: 0; margin-top: 1rem; }
.act ul { list-style: none; padding: 0; margin: 0; }
.act li { padding: 0.5rem 0; border-bottom: 1px solid var(--rule); }
.act li:last-child { border-bottom: 0; }
.act p { margin: 0.25rem 0; }
.button { display: inline-block; font-weight: 700; color: var(--on-accent); background: var(--accent);
  text-decoration: none; padding: 0.55rem 1rem; border-radius: 4px; margin: 0.35rem 0.75rem 0.25rem 0; }
.button:hover { background: var(--accent-hover); color: var(--on-accent); }
.official { font-family: var(--serif); font-size: 1.1rem; }

.flag h3 { font-family: var(--sans); }
.why { margin: 0 0 0.5rem; }
ul.quotes > li { margin: 0 0 1rem; }
.flag-ref { margin: 0 0 0.25rem; }
blockquote { position: relative; margin: 0.25rem 0 0; padding: 0 0 0 1.75rem; max-width: 68ch;
  font-family: var(--serif); font-size: 1.05rem; line-height: 1.55; color: var(--ink); }
blockquote::before { content: "\\201C"; position: absolute; left: 0; top: -0.3rem;
  font: 700 2.4rem/1 var(--serif); color: var(--rule-strong); }

details { margin: 0.5rem 0 1rem; }
summary { cursor: pointer; font-weight: 700; color: var(--accent); }
.cite { font-size: 0.95rem; }

table { width: 100%; border-collapse: collapse; margin: 0.5rem 0 1rem; font-size: 0.95rem;
  font-variant-numeric: tabular-nums; }
th { text-align: left; font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.06em;
  color: var(--ink-2); border-bottom: 1px solid var(--rule-strong); padding: 0.4rem 0.6rem 0.4rem 0; }
td { border-bottom: 1px solid var(--rule); padding: 0.55rem 0.6rem 0.55rem 0; vertical-align: top; }
.num { text-align: right; white-space: nowrap; }
.nowrap { white-space: nowrap; }

/* Changes page */
.change { padding: 0.25rem 0 0.75rem; border-bottom: 1px solid var(--rule); }
.change h3 { margin-top: 1.25rem; }
.diff { font-family: var(--serif); font-size: 1.02rem; max-width: 72ch; }
ins { background: var(--ins); text-decoration: underline; text-decoration-thickness: 1px; }
del { background: var(--del); }

/* Guide */
ol.steps { padding-left: 1.25rem; }
ol.steps li { margin-bottom: 0.6rem; }
.glossary dt { font-weight: 700; margin-top: 1.1rem; scroll-margin-top: 1rem; }
.glossary dd { margin: 0.2rem 0 0; }
:target { scroll-margin-top: 1rem; }
.glossary dt:target, .flag:target h3 { text-decoration: underline; text-decoration-color: var(--accent);
  text-decoration-thickness: 3px; }

/* Pagefind search UI */
.pagefind { --pagefind-ui-primary: var(--accent); --pagefind-ui-text: var(--ink);
  --pagefind-ui-background: var(--paper); --pagefind-ui-border: var(--rule-strong);
  --pagefind-ui-tag: var(--paper-2); --pagefind-ui-border-width: 2px; --pagefind-ui-border-radius: 4px;
  --pagefind-ui-font: var(--sans); --pagefind-ui-scale: 1; margin-top: 1rem; }
.pagefind .pagefind-ui__result-link { font-family: var(--serif); }


/* Distilled layout: folded sections and compact facts */
.newhere { font-size: 0.95rem; margin-top: 0.25rem; }
.facts { font-family: var(--serif); font-size: 1.3rem; line-height: 1.4; margin: 0 0 1rem; }
.found-list .n { display: inline-block; min-width: 2.2ch; font-weight: 700; font-variant-numeric: tabular-nums;
  color: var(--ink); }
.found-list a { font-weight: 400; text-decoration: none; color: var(--ink); }
.found-list a:hover { color: var(--accent); text-decoration: underline; }
.more-powers { margin: 0.25rem 0 0; }
.help { display: inline-grid; place-items: center; width: 1.3rem; height: 1.3rem; border-radius: 50%;
  border: 1px solid var(--rule-strong); font: 700 0.8rem/1 var(--sans); text-decoration: none;
  color: var(--ink-2); vertical-align: 0.3em; margin-left: 0.25rem; }
.act .button { display: block; text-align: center; margin: 0.75rem 0 0.5rem; }
.count { color: var(--ink-2); font: 400 0.95rem var(--sans); }
details.section { border-top: 1px solid var(--rule); margin-top: 2rem; }
details.section > summary { list-style: none; display: flex; align-items: baseline; gap: 0.75rem;
  padding-top: 0.9rem; color: var(--ink); }
details.section > summary::-webkit-details-marker { display: none; }
details.section > summary h2 { display: inline; border: 0; margin: 0; padding: 0; }
details.section > summary::before, details.flag > summary::before { content: "+"; display: inline-block;
  width: 1ch; font: 700 1.2rem/1 var(--sans); color: var(--accent); }
details.section[open] > summary::before, details.flag[open] > summary::before { content: "–"; }
.flags { border-top: 1px solid var(--rule); }
details.flag { border-bottom: 1px solid var(--rule); }
details.flag > summary { list-style: none; display: flex; align-items: baseline; gap: 0.6rem;
  padding: 0.7rem 0; cursor: pointer; color: var(--ink); }
details.flag > summary::-webkit-details-marker { display: none; }
.flag-name { font-weight: 700; }
details.flag[open] { padding-bottom: 0.75rem; }
.sources { margin-top: 2.5rem; }
.sources p { line-height: 1.9; }

.term { color: var(--ink-2); font-size: 0.9em; }
/* Key facts grid */
.facts-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr)); gap: 0;
  margin: 1.75rem 0 2rem; border-top: 1px solid var(--rule-strong); border-bottom: 1px solid var(--rule); }
.facts-grid > div { padding: 0.75rem 1.25rem 0.85rem 0; }
.facts-grid dt { font-size: 0.75rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em;
  color: var(--ink-2); margin-bottom: 0.3rem; }
.facts-grid dd { margin: 0; font-family: var(--serif); font-size: 1.15rem; line-height: 1.3; }
.fact-note { font-family: var(--sans); font-size: 0.85rem; color: var(--ink-2); }
.facts-grid cite.act-name { font-size: 1.05rem; }

/* Ranked bars: one hue, the count as text (dataviz: thin marks, 4px rounded data end) */
:root { --bar: oklch(52% 0.11 255); }
@media (prefers-color-scheme: dark) { :root { --bar: oklch(64% 0.11 255); } }
ul.bars { list-style: none; padding: 0; margin: 0.5rem 0 0.25rem; }
ul.bars li a { display: grid; grid-template-columns: minmax(0, 1fr) 9rem 5.5rem; gap: 1rem;
  align-items: center; padding: 0.45rem 0; color: var(--ink); text-decoration: none;
  border-bottom: 1px solid var(--rule); }
ul.bars li:last-child a { border-bottom: 0; }
ul.bars li a:hover .bar-name { color: var(--accent); text-decoration: underline; }
.bar-track { height: 10px; }
.bar { display: block; height: 10px; background: var(--bar); border-radius: 0 4px 4px 0; }
.bar-n { font-size: 0.9rem; color: var(--ink-2); font-variant-numeric: tabular-nums; text-align: right; }
.facts { font-size: 1.15rem; }

/* Rights tags */
.rights-lead { margin: 1.25rem 0 0.4rem; }
ul.tags { list-style: none; padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: 0.4rem; }
ul.tags li { border: 1px solid var(--rule-strong); border-radius: 999px; padding: 0.1rem 0.7rem;
  font-size: 0.9rem; }
ul.tags li.more-tag { border-style: dashed; }

/* Rows with a number column */
ul.rows > li { display: grid; grid-template-columns: 6.5rem 1fr; gap: 1.25rem; }
.rail { margin: 0; display: flex; flex-direction: column; font-family: var(--serif); }
.rail .big { font-size: 1.6rem; font-weight: 700; line-height: 1.1; font-variant-numeric: tabular-nums; }
.rail .small { color: var(--ink-2); font-family: var(--sans); font-size: 0.8rem; line-height: 1.2; }
.rail.none .big { color: var(--ink-2); font-weight: 400; }

/* Rhythm: generous between sections, tight inside */
main > section + section, .glance + h2 { margin-top: 3.5rem; }

.contents { margin: 0 0 1rem; }
.contents h2 { font-size: 1.25rem; border-top: 0; margin: 0 0 0.25rem; padding-top: 0; }
.contents-list { list-style: none; padding: 0; margin: 0.25rem 0 0; max-width: 46rem; }
.contents-list li { display: grid; grid-template-columns: 6.5rem 1fr; gap: 0.75rem; padding: 0.2rem 0;
  align-items: baseline; }
.contents-list li.sub { grid-template-columns: 6.5rem 1fr; padding-left: 1.5rem; }
.contents-list .num { color: var(--ink-2); font-size: 0.85rem; text-align: left; }
.official-list { font-family: var(--serif); font-size: 1.05rem; }
details.official-summary { margin: 0.5rem 0 1rem; }
details.official-summary > summary { font-weight: 700; color: var(--accent); }
.in-short { margin-top: 1.25rem !important; }
.in-short { font-family: var(--serif); font-size: 1.15rem; line-height: 1.5; max-width: 66ch;
  margin: 0 0 1.5rem; }
cite.act-name { font-style: italic; }
details.full { margin: 0.35rem 0 0 1.75rem; }
details.full > summary { font-size: 0.9rem; }
.clause { font-family: var(--serif); font-size: 1rem; line-height: 1.55; max-width: 68ch;
  margin-top: 0.4rem; padding-top: 0.4rem; border-top: 1px solid var(--rule); }
ul.feeds li { padding: 0.3rem 0; }
.ext { display: inline-block; margin-left: 0.15em; font-size: 0.8em; text-decoration: none; }
.rights-line { margin: 1rem 0 0; }
.found-list strong { font-variant-numeric: tabular-nums; }

/* Small screens */
@media (max-width: 40rem) {
  ul.bars li a { grid-template-columns: minmax(0, 1fr) 4.5rem; }
  .bar-track { display: none; }
  ul.rows > li { grid-template-columns: 4.5rem 1fr; gap: 0.75rem; }
  .track { grid-template-columns: 1fr; gap: 0.1rem; }
  .track li { padding: 0 0 0 1.6rem; }
  .track li::before { top: 0; bottom: 0; left: 0.33rem; right: auto; width: 2px; height: auto; }
  .track li::after { top: 0.3rem; }
  ul.deadlines > li { grid-template-columns: 1fr; gap: 0.25rem; }
  .date { flex-direction: row; gap: 0.5rem; align-items: baseline; }
  .search-header { flex-basis: 100%; }
  th:nth-child(3), td:nth-child(3) { display: none; }
}
@media (prefers-reduced-motion: reduce) { * { scroll-behavior: auto !important; transition: none !important; } }
@media print {
  header.site nav, .search, .skip, .act .button { display: none; }
  body { background: none; color: black; }
}
"""
