"""Build a static website from the billwatch database.

    billwatch site --out site            # then deploy the folder, e.g. to Cloudflare Pages

Every value from APH is HTML-escaped. Links are relative, so the output works at any
address and from a local folder. Pages have no inline scripts, so a strict
Content-Security-Policy (see _HEADERS) applies. Each page carries the APH attribution
that the CC BY-NC-ND 4.0 licence needs, and the billwatch disclaimer.
"""

from __future__ import annotations

import html
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from . import diff as diff_mod

DEFAULT_BASE_URL = "https://billwatch-au.pages.dev"
SOURCE_URL = "https://github.com/nospi/billwatch"
DISCLAIMER = "Flags are reasons to read a clause. They are not legal conclusions."
ATTRIBUTION = (
    "Bill text, explanatory memoranda and committee details are quoted unchanged from the "
    '<a href="https://www.aph.gov.au/">Parliament of Australia website</a>, licensed under '
    '<a href="https://creativecommons.org/licenses/by-nc-nd/4.0/">CC BY-NC-ND 4.0</a>.'
)
QUOTES_PER_RULE = 5


def e(value) -> str:
    """HTML-escape any value (None becomes an empty string)."""
    return "" if value is None else html.escape(str(value), quote=True)


def build(store, rules, out: Path, base_url: str = DEFAULT_BASE_URL, search: bool = True) -> dict:
    """Write the whole site to `out` (replacing it). Returns counts for the caller."""
    # The JSON shapes are the CLI's `--json` shapes; import here to avoid a cycle.
    from . import cli

    now = datetime.now(UTC)
    # Empty the folder but keep it: it can be a mounted volume, which cannot be removed.
    out.mkdir(parents=True, exist_ok=True)
    for child in out.iterdir():
        shutil.rmtree(child) if child.is_dir() and not child.is_symlink() else child.unlink()
    (out / "assets").mkdir()
    (out / "assets" / "style.css").write_text(_CSS)
    (out / "assets" / "search.js").write_text(_SEARCH_JS)
    (out / "_headers").write_text(_HEADERS)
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
    ctx = _Ctx(out, now, base_url, search)

    _index(ctx, bills, full, deadlines, amended, labels)
    _bills_list(ctx, bills, labels)
    for b in bills:
        _bill_page(ctx, b, full[b["id"]], amended.get(b["id"]), labels)
        if b["id"] in amended:
            _changes_page(ctx, b, *amended[b["id"]], labels)
    _deadlines_page(ctx, deadlines)
    _amended_page(ctx, amended, store, labels)
    _flags_pages(ctx, bills, full, labels)
    _about_page(ctx)
    _search_page(ctx)
    _not_found(ctx)
    _feeds(ctx, bills, summary, deadlines)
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


class _Ctx:
    def __init__(self, out: Path, now: datetime, base_url: str, search: bool):
        self.out, self.now, self.base_url, self.search = out, now, base_url.rstrip("/"), search
        self.pages: list[str] = []

    def write(self, path: str, title: str, body: str, description: str = ""):
        """Write an HTML page at `path` (e.g. "bills/r7454/"). Links inside use `root`."""
        depth = path.count("/")
        root = "../" * depth
        target = (
            self.out / path / "index.html" if path.endswith("/") or not path else self.out / path
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_layout(root, title, body.replace("{root}", root), description, self))
        if path != "404.html":
            self.pages.append(path)


# -------------------------------------------------------------------- pages


def _index(ctx, bills, full, deadlines, amended, labels):
    recent = [b for b in bills if (b["activity"] or "") >= _days_ago(ctx.now, 30)]
    recent.sort(key=lambda b: -(b["score"] or 0))
    gained = [(bid, a) for bid, a in amended.items() if a[2].gained]
    body = f"""
<section class="intro">
  <h1>Watch the bills in the Parliament of Australia</h1>
  <p>billwatch reads every bill on the Parliament website. It flags clauses that give new
  powers, lists the rights that the government's own Statement of Compatibility says a bill
  limits, keeps every version of every bill, and shows when you can still make a submission
  to a committee.</p>
  <p class="note">{e(DISCLAIMER)} Read the clause, then decide.</p>
</section>

<section>
  <h2>Submissions closing soon</h2>
  {_deadline_table(deadlines[:6]) if deadlines else "<p>No inquiries into bills are open for submissions now.</p>"}
  <p><a href="{{root}}deadlines/">All open inquiries</a> · <a href="{{root}}feeds/deadlines.xml">Deadlines feed</a></p>
</section>

<section>
  <h2>Active in the last 30 days</h2>
  {_bill_table(recent[:25], labels) if recent else "<p>No bill had a stage in the last 30 days.</p>"}
  <p><a href="{{root}}bills/">All {len(bills)} bills</a> · <a href="{{root}}feeds/bills.xml">Bills feed</a></p>
</section>

<section>
  <h2>Amended to add flagged powers</h2>
  <p>Bills whose latest text has flags that the text as introduced did not have.</p>
  {_amended_list(gained[:6], {b["id"]: b for b in bills}, labels) if gained else "<p>None found.</p>"}
  <p><a href="{{root}}amended/">All amended bills with new flags</a></p>
</section>
"""
    ctx.write("", "billwatch", body, "Watch the bills in the Parliament of Australia.")


def _bills_list(ctx, bills, labels):
    body = f"""
<h1>All bills</h1>
<p>{len(bills)} bills, most recent activity first. The score puts bills in order; it does not
measure how bad a bill is. <a href="{{root}}about/#score">How the score works</a>.</p>
{_bill_table(bills, labels)}
"""
    ctx.write("bills/", "All bills", body, "Every bill billwatch has stored.")


def _bill_page(ctx, b, j, amended, labels):
    bid = b["id"]
    meta = " · ".join(
        e(x)
        for x in (bid, j["type"], j["sponsor_or_portfolio"], j["originating_house"], j["status"])
        if x
    )
    parts = [
        f'<p class="meta">{meta}</p>',
        (
            f'<p><a href="{e(j["url"])}">Bill page on aph.gov.au</a> · '
            f'<a href="{{root}}api/bills/{e(bid)}.json">JSON</a></p>'
        ),
    ]
    if j["summary"]:
        parts.append(f"<h2>Summary</h2><p>{e(j['summary'])}</p>")
    if j["inquiries"]:
        parts.append(
            "<h2>Committee inquiries</h2>" + "".join(_inquiry_card(i) for i in j["inquiries"])
        )

    parts.append(
        f"<h2>Flags <span class='score'>score {e(j['score'] if j['score'] is not None else '–')}</span></h2>"
    )
    parts.append(_flag_groups(j["flags"], labels) if j["flags"] else "<p>No rule matched.</p>")

    rights = j["rights_in_statement_of_compatibility"]
    parts.append("<h2>Rights the government says this bill engages</h2>")
    if rights is None:
        parts.append("<p class='muted'>No Statement of Compatibility found.</p>")
    elif not rights:
        parts.append(
            "<p>The explanatory memorandum says the bill does not engage any human rights.</p>"
        )
    else:
        items = "".join(
            f"<li>{e(r['name'])}: {'<strong>limits</strong>' if r['limited'] else 'engages'}"
            f" <span class='muted'>({r['mentions']} mentions)</span></li>"
            for r in sorted(rights, key=lambda r: (not r["limited"], -r["mentions"]))
        )
        parts.append(
            "<p>From the Statement of Compatibility with Human Rights in the explanatory "
            f"memorandum. “Limits” means a sentence in the statement says the bill limits the right.</p><ul>{items}</ul>"
        )

    if j["progress"]:
        rows = "".join(
            f"<tr><td class='nowrap'>{e(s['date'])}</td><td>{e(s['event'])}</td><td>{e(_short(s['chamber']))}</td></tr>"
            for s in j["progress"]
        )
        parts.append(
            f"<h2>Progress</h2><table><thead><tr><th>Date</th><th>Stage</th><th>Chamber</th></tr></thead><tbody>{rows}</tbody></table>"
        )

    texts = [v for v in j["versions"] if v["kind"] == "bill"]
    ems = [v for v in j["versions"] if v["kind"] == "em"]
    if texts or ems:
        items = "".join(
            f"<li><a href='{e(v['url'])}'>Bill text: {e(_version_label(v['label']))}</a></li>"
            for v in texts
        )
        items += "".join(
            f"<li><a href='{e(v['url'])}'>Explanatory memorandum: {e(v['label'])}</a></li>"
            for v in ems
        )
        changes = ""
        if amended:
            _first, _last, cmp = amended
            n = cmp.counts()
            changes = (
                f"<p><a href='{{root}}bills/{e(bid)}/changes/'>Compare the text as introduced with the latest text</a>: "
                f"{n['changed']} clauses changed, {n['added']} added, {n['removed']} removed"
                f"{f', <strong>{len(cmp.gained)} flags gained</strong>' if cmp.gained else ''}.</p>"
            )
        parts.append(f"<h2>Versions</h2>{changes}<ul>{items}</ul>")

    body = f"<article data-pagefind-body><h1>{e(j['title'])}</h1>{''.join(parts)}</article>"
    ctx.write(f"bills/{bid}/", j["title"], body, (j["summary"] or j["title"])[:200])


def _changes_page(ctx, b, first, last, cmp, labels):
    n = cmp.counts()
    parts = [
        f"<h1>Changes: {e(b['title'])}</h1>",
        (
            f"<p class='meta'>{e(_version_label(first['label']))} → {e(_version_label(last['label']))} · "
            f"{n['changed']} changed · {n['added']} added · {n['removed']} removed</p>"
        ),
        (
            f"<p><a href='{{root}}bills/{e(b['id'])}/'>Back to the bill</a>. This page shows what changed in the "
            "text. It does not show who proposed the change; see Hansard and the amendment sheets on aph.gov.au.</p>"
        ),
    ]
    for title, hits in (("Flags gained", cmp.gained), ("Flags lost", cmp.lost)):
        if hits:
            items = "".join(
                f"<li><strong>{e(labels[h.rule].label if h.rule in labels else h.rule)}</strong>: "
                f"{e(h.ref)} {e(h.heading)}<blockquote>{e(h.snippet)}</blockquote></li>"
                for h in hits
            )
            parts.append(f"<h2>{title} ({len(hits)})</h2><ul class='flags'>{items}</ul>")
    parts.append("<h2>Changed clauses</h2>")
    for c in cmp.changes:
        parts.append(
            f"<section class='change'><h3>{e(c.kind.capitalize())}: {e(c.ref)} {e(c.heading)}</h3>"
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
            parts.append(
                f"<p class='diff muted'>{e(text[:600])}{'…' if len(text) > 600 else ''}</p>"
            )
        parts.append("</section>")
    ctx.write(f"bills/{b['id']}/changes/", f"Changes: {b['title']}", "".join(parts))


def _deadlines_page(ctx, deadlines):
    body = f"""
<h1>Open inquiries into bills</h1>
<p>Committee inquiries that still accept submissions, soonest first. A submission is your
written view, sent to the committee. Each committee page explains how to make one.</p>
{_deadline_table(deadlines) if deadlines else "<p>No inquiries into bills are open for submissions now.</p>"}
<p><a href="{{root}}feeds/deadlines.xml">Deadlines feed</a> · <a href="{{root}}api/deadlines.json">JSON</a></p>
"""
    ctx.write(
        "deadlines/",
        "Open inquiries",
        body,
        "Committee inquiries into bills that still accept submissions.",
    )


def _amended_page(ctx, amended, store, labels):
    gained = sorted(
        ((bid, a) for bid, a in amended.items() if a[2].gained),
        key=lambda x: (-len({h.rule for h in x[1][2].gained}), -len(x[1][2].gained)),
    )
    bills = {bid: store.get(bid) for bid, _ in gained}
    body = f"""
<h1>Amended to add flagged powers</h1>
<p>{len(gained)} of {len(amended)} amended bills have flags in their latest text that the text
as introduced did not have. Late amendments get less attention. Some flags are cross-references
or safeguards; read each clause.</p>
{_amended_list(gained, bills, labels) if gained else "<p>None found.</p>"}
"""
    ctx.write("amended/", "Amended to add flagged powers", body)


def _flags_pages(ctx, bills, full, labels):
    by_rule: dict[str, list[tuple[dict, int]]] = {r: [] for r in labels}
    for b in bills:
        counts: dict[str, int] = {}
        for f in full[b["id"]]["flags"]:
            counts[f["rule"]] = counts.get(f["rule"], 0) + 1
        for rule, n in counts.items():
            by_rule.setdefault(rule, []).append((b, n))
    rows = "".join(
        f"<tr><td><a href='{{root}}flags/{e(rid)}/'>{e(r.label)}</a></td><td>{e(r.why)}</td>"
        f"<td class='num'>{r.weight}</td><td class='num'>{len(by_rule.get(rid, []))}</td></tr>"
        for rid, r in labels.items()
    )
    ctx.write(
        "flags/",
        "Flags",
        "<h1>Flags</h1><p>Each flag is a rule that looks for words in a clause. The rules are "
        f"public: <a href='{SOURCE_URL}/blob/main/src/billwatch/rules.yaml'>rules.yaml</a>.</p>"
        f"<table><thead><tr><th>Flag</th><th>Why it matters</th><th>Weight</th><th>Bills</th></tr></thead><tbody>{rows}</tbody></table>",
    )
    for rid, rule in labels.items():
        items = sorted(by_rule.get(rid, []), key=lambda x: -(x[0]["score"] or 0))
        rows = "".join(
            f"<tr><td><a href='{{root}}bills/{e(b['id'])}/'>{e(b['title'])}</a><br><span class='muted'>{e(b['id'])} · {e(b['status'])}</span></td>"
            f"<td class='num'>{n}</td><td class='num'>{e(b['score'])}</td></tr>"
            for b, n in items
        )
        table = (
            f"<table><thead><tr><th>Bill</th><th>Clauses</th><th>Score</th></tr></thead><tbody>{rows}</tbody></table>"
            if items
            else "<p>No stored bill has this flag.</p>"
        )
        ctx.write(
            f"flags/{rid}/", rule.label, f"<h1>{e(rule.label)}</h1><p>{e(rule.why)}</p>{table}"
        )


def _about_page(ctx):
    body = f"""
<h1>About billwatch</h1>
<p>billwatch is a free, open-source tool. It reads the bills on the Parliament of Australia
website, flags clauses that give new powers, and shows when committees accept submissions.
The source code, the rules and the data are public: <a href="{SOURCE_URL}">{SOURCE_URL}</a>.</p>

<h2>What a flag means</h2>
<p>A flag means that a rule found certain words in a clause, for example “not excused from
… on the ground that … might tend to incriminate”. {e(DISCLAIMER)} Some flags match a clause
that protects a right, or that only refers to another section. Always read the clause.</p>

<h2 id="score">How the score works</h2>
<p>Each rule has a weight from 1 to 3. A bill's score is the sum of the weights of the rules
that match at least once, plus 1 for each right that the explanatory memorandum says the bill
limits. The score puts bills in order. It does not measure how bad a bill is, and a bill with
a score of 0 can still be important.</p>

<h2>What billwatch does not do</h2>
<ul>
  <li>It does not cover state or territory parliaments.</li>
  <li>It does not show who proposed an amendment.</li>
  <li>It shows only current committee inquiries.</li>
  <li>It does not give legal advice or take a political side.</li>
</ul>

<h2>Run your own copy</h2>
<p>Technical users can run billwatch on their own server. Do not run it, or any tool you do
not need, on a computer that holds sensitive work such as client files. See the
<a href="{SOURCE_URL}/blob/main/docs/self-hosting.md">self-hosting guide</a>.</p>

<h2>For AI assistants</h2>
<p>The same data is available as JSON: <a href="{{root}}api/bills.json">api/bills.json</a>,
<a href="{{root}}api/deadlines.json">api/deadlines.json</a>,
<a href="{{root}}api/amended.json">api/amended.json</a>, and one file per bill under
<code>api/bills/</code>. The fields are described in
<a href="{SOURCE_URL}/blob/main/AGENTS.md">AGENTS.md</a>.</p>

<h2>Copyright</h2>
<p>{ATTRIBUTION} billwatch is not affiliated with the Parliament of Australia.
The billwatch code is under the MIT licence.</p>
"""
    ctx.write("about/", "About billwatch", body)


def _search_page(ctx):
    if ctx.search:
        body = (
            "<h1>Search</h1><p>Search the bill reports: titles, summaries, flags and quoted clauses.</p>"
            '<link rel="stylesheet" href="{root}pagefind/pagefind-ui.css">'
            '<div id="search"></div>'
            '<script src="{root}pagefind/pagefind-ui.js"></script>'
            '<script src="{root}assets/search.js"></script>'
        )
    else:
        body = "<h1>Search</h1><p>Search is not available in this copy of the site.</p>"
    ctx.write("search/", "Search", body)


def _not_found(ctx):
    # Cloudflare Pages serves /404.html at any depth, so its links must be absolute.
    body = "<h1>Page not found</h1><p><a href='/'>Go to the home page</a>.</p>"
    target = ctx.out / "404.html"
    target.write_text(_layout("/", "Page not found", body, "", ctx))


# ------------------------------------------------------------ feeds and API


def _feeds(ctx, bills, summary, deadlines):
    updated = ctx.now.strftime("%Y-%m-%dT%H:%M:%SZ")
    entries = []
    for b in [b for b in bills if b["activity"]][:60]:
        s = summary[b["id"]]
        stage = s["latest_stage"] or {}
        link = f"{ctx.base_url}/bills/{b['id']}/"
        flags = ", ".join(s["flags"][:6]) or "no flags"
        entries.append(
            f"<entry><id>tag:billwatch,{b['activity']}:{b['id']}:{xml_escape(stage.get('event', ''))}</id>"
            f"<title>{xml_escape(b['title'])}: {xml_escape(stage.get('event', ''))}</title>"
            f'<link href="{xml_escape(link)}"/><updated>{b["activity"]}T00:00:00Z</updated>'
            f"<summary>{xml_escape(f'Score {s["score"]}. Flags: {flags}. {DISCLAIMER}')}</summary></entry>"
        )
    _atom(ctx, "feeds/bills.xml", "billwatch: bill activity", "", updated, entries)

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


def _bill_table(bills, labels) -> str:
    rows = []
    for b in bills:
        stage = b["progress"][-1] if b["progress"] else None
        rules = sorted(
            {h["rule"] for h in b["hits"] or []},
            key=lambda r: -(labels[r].weight if r in labels else 0),
        )
        flags = ", ".join(e(labels[r].label if r in labels else r) for r in rules[:3])
        if len(rules) > 3:
            flags += f" <span class='muted'>+{len(rules) - 3}</span>"
        rows.append(
            f"<tr><td><a href='{{root}}bills/{e(b['id'])}/'>{e(b['title'])}</a>"
            f"<br><span class='muted'>{e(b['id'])} · {e(b['type'])} · {e(b['who'])}</span></td>"
            f"<td>{e(stage['event']) if stage else ''}<br><span class='muted'>{e(stage['date']) if stage else ''}"
            f"{' · ' + e(_short(stage['chamber'])) if stage else ''}</span></td>"
            f"<td class='num'>{e(b['score'] if b['score'] is not None else '–')}</td><td class='flagcol'>{flags}</td></tr>"
        )
    return (
        "<table><thead><tr><th>Bill</th><th>Latest stage</th><th>Score</th><th>Top flags</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _deadline_table(deadlines) -> str:
    rows = []
    for d in deadlines:
        left = d["days_left"]
        cls = "soon" if left is not None and left <= 14 else ""
        when = e(_human(d["submissions_close"])) if d["submissions_close"] else "Not published"
        left_text = f"{left} days left" if left is not None else e(d["status"])
        bills = "<br>".join(
            f"<a href='{{root}}bills/{e(x['id'])}/'>{e(x['title'] or x['id'])}</a>"
            f" <span class='muted'>score {e(x['score'] if x['score'] is not None else '–')}</span>"
            for x in d["bills"]
        )
        rows.append(
            f"<tr class='{cls}'><td class='nowrap'><strong>{when}</strong><br><span class='muted'>{left_text}</span></td>"
            f"<td>{bills}</td><td>{e(d['committee'])}<br><a href='{e(d['url'])}'>Committee page and submissions</a></td></tr>"
        )
    return (
        "<table><thead><tr><th>Submissions close</th><th>Bill</th><th>Committee</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _amended_list(gained, bills, labels) -> str:
    items = []
    for bid, (first, last, cmp) in gained:
        b = bills.get(bid)
        if not b:
            continue
        flags = "".join(
            f"<li>{e(labels[h.rule].label if h.rule in labels else h.rule)}: {e(h.ref)}</li>"
            for h in cmp.gained[:5]
        )
        more = f"<li class='muted'>+{len(cmp.gained) - 5} more</li>" if len(cmp.gained) > 5 else ""
        items.append(
            f"<li><a href='{{root}}bills/{e(bid)}/changes/'>{e(b['title'])}</a> "
            f"<span class='muted'>{e(bid)} · {e(_version_label(first['label']))} → {e(_version_label(last['label']))} · {e(b['status'])}</span>"
            f"<ul>{flags}{more}</ul></li>"
        )
    return f"<ul class='amended'>{''.join(items)}</ul>"


def _flag_groups(flags, labels) -> str:
    groups: dict[str, list[dict]] = {}
    for f in flags:
        groups.setdefault(f["rule"], []).append(f)
    out = []
    for rid, fs in groups.items():
        quotes = "".join(
            f"<li><strong>{e(f['ref'])}</strong> {e(f['heading'])}"
            f"{' <span class=muted>(' + e(f['location']) + ')</span>' if f['location'] else ''}"
            f"<blockquote>{e(f['quote'])}</blockquote></li>"
            for f in fs[:QUOTES_PER_RULE]
        )
        also = ""
        if len(fs) > QUOTES_PER_RULE:
            also = (
                f"<p class='muted'>Also: {e(', '.join(f['ref'] for f in fs[QUOTES_PER_RULE:]))}</p>"
            )
        out.append(
            f"<section class='flag'><h3><a href='{{root}}flags/{e(rid)}/'>{e(fs[0]['label'])}</a> "
            f"<span class='muted'>({len(fs)})</span></h3><p class='why'>{e(fs[0]['why'])}</p>"
            f"<ul class='flags'>{quotes}</ul>{also}</section>"
        )
    return "".join(out)


def _inquiry_card(i) -> str:
    left = i["days_left"]
    when = (
        f"Submissions close <strong>{e(_human(i['submissions_close']))}</strong>"
        + (f" ({left} days left)" if left is not None and left >= 0 else " (closed)")
        if i["submissions_close"]
        else "No closing date published"
    )
    return (
        f"<div class='card'><p>{e(i['committee'])}. {when}. Report due {e(_human(i['reporting_date']))}. "
        f"Status: {e(i['status'] or 'unknown')}.</p>"
        f"<p><a href='{e(i['url'])}'>Committee page and how to make a submission</a></p></div>"
    )


def _layout(root, title, body, description, ctx) -> str:
    updated = f"{ctx.now.day} {ctx.now:%B %Y, %H:%M} UTC"  # no "%-d": not on Windows
    return f"""<!DOCTYPE html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)}{"" if title == "billwatch" else " · billwatch"}</title>
<meta name="description" content="{e(description or "Watch the bills in the Parliament of Australia.")}">
<link rel="stylesheet" href="{root}assets/style.css">
<link rel="alternate" type="application/atom+xml" title="Bill activity" href="{root}feeds/bills.xml">
<link rel="alternate" type="application/atom+xml" title="Submission deadlines" href="{root}feeds/deadlines.xml">
</head>
<body>
<header class="site">
  <a class="brand" href="{root or "./"}">billwatch</a>
  <nav>
    <a href="{root}deadlines/">Deadlines</a>
    <a href="{root}bills/">Bills</a>
    <a href="{root}amended/">Amended</a>
    <a href="{root}flags/">Flags</a>
    <a href="{root}search/">Search</a>
    <a href="{root}about/">About</a>
  </nav>
</header>
<main>
{body}
</main>
<footer class="site">
  <p>{e(DISCLAIMER)} billwatch does not give legal advice.</p>
  <p>{ATTRIBUTION} Not affiliated with the Parliament of Australia.</p>
  <p>Updated {e(updated)} · <a href="{SOURCE_URL}">Source code (MIT)</a> · <a href="{root}about/">About</a></p>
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


def _days_ago(now: datetime, days: int) -> str:
    from datetime import timedelta

    return (now - timedelta(days=days)).date().isoformat()


# -------------------------------------------------------------------- static

_HEADERS = """/*
  X-Content-Type-Options: nosniff
  X-Frame-Options: DENY
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=(), interest-cohort=()
  Content-Security-Policy: default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'none'

/api/*
  Access-Control-Allow-Origin: *
  Content-Type: application/json; charset=utf-8
"""

_SEARCH_JS = """window.addEventListener("DOMContentLoaded", function () {
  if (window.PagefindUI) {
    new PagefindUI({ element: "#search", showSubResults: true, showImages: false });
  }
});
"""

_CSS = """
:root { --fg: #1d2330; --muted: #5d6675; --bg: #ffffff; --line: #e3e6eb; --accent: #1f4e79;
        --soft: #f5f7fa; --warn: #fff4d6; --warn-line: #e0a800; --ins: #e3f5e6; --del: #fbe3e4; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #e6e9ee; --muted: #a2aab6; --bg: #14171c; --line: #2b313a; --accent: #8cb8e8;
          --soft: #1c2027; --warn: #3a3016; --warn-line: #c99a10; --ins: #1d3a24; --del: #44222a; }
}
* { box-sizing: border-box; }
body { margin: 0; font: 16px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; color: var(--fg); background: var(--bg); }
a { color: var(--accent); }
header.site, main, footer.site { max-width: 64rem; margin: 0 auto; padding: 0 1.25rem; }
header.site { display: flex; flex-wrap: wrap; gap: .5rem 1.5rem; align-items: baseline; padding-top: 1rem; padding-bottom: .75rem; border-bottom: 1px solid var(--line); }
header.site .brand { font-weight: 700; font-size: 1.25rem; text-decoration: none; color: var(--fg); }
header.site nav { display: flex; flex-wrap: wrap; gap: .25rem 1rem; }
header.site nav a { text-decoration: none; }
main { padding-top: 1rem; padding-bottom: 2rem; }
h1 { font-size: 1.75rem; line-height: 1.25; margin: 1rem 0 .5rem; }
h2 { font-size: 1.3rem; margin: 2rem 0 .5rem; padding-bottom: .25rem; border-bottom: 2px solid var(--line); }
h3 { font-size: 1.05rem; margin: 1.25rem 0 .25rem; }
.intro p { max-width: 46rem; }
.note { background: var(--warn); border-left: 4px solid var(--warn-line); padding: .5rem .75rem; }
.meta, .muted { color: var(--muted); }
.muted { font-size: .9em; }
.score { font-size: .8em; font-weight: 400; color: var(--muted); }
table { width: 100%; border-collapse: collapse; margin: .5rem 0 1rem; font-size: .95rem; }
th { text-align: left; font-size: .8rem; text-transform: uppercase; letter-spacing: .03em; color: var(--muted); border-bottom: 2px solid var(--line); padding: .4rem .5rem; }
td { border-bottom: 1px solid var(--line); padding: .5rem; vertical-align: top; }
td.num { text-align: right; white-space: nowrap; }
td.nowrap, .nowrap { white-space: nowrap; }
td.flagcol { font-size: .9em; }
tr.soon td:first-child strong { color: #b3261e; }
@media (prefers-color-scheme: dark) { tr.soon td:first-child strong { color: #ff8a80; } }
blockquote { margin: .35rem 0 .75rem; padding: .4rem .75rem; background: var(--soft); border-left: 3px solid var(--accent); font-size: .92em; }
ul.flags { padding-left: 1.1rem; }
.why { font-style: italic; color: var(--muted); margin: 0 0 .25rem; }
.card { background: var(--soft); border: 1px solid var(--line); border-radius: 6px; padding: .25rem 1rem; margin: .5rem 0; }
.diff { font-size: .92em; }
ins { background: var(--ins); text-decoration: none; }
del { background: var(--del); }
section.change { border-bottom: 1px solid var(--line); padding-bottom: .5rem; }
ul.amended > li { margin-bottom: .75rem; }
code { background: var(--soft); padding: 0 .25rem; border-radius: 3px; }
footer.site { border-top: 1px solid var(--line); padding-top: 1rem; padding-bottom: 2rem; font-size: .85rem; color: var(--muted); }
@media (max-width: 40rem) { table, thead, tbody, tr, td, th { font-size: .9rem; } td.flagcol { display: none; } th:last-child { display: none; } }
"""
