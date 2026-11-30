"""billwatch command line."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.progress import track
from rich.table import Table

from . import analyse, aph, clauses, diff, docx, links
from .store import Store

app = typer.Typer(
    help="Watch federal bills, flag coercive powers, and cite the clauses. Runs on demand.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

DISCLAIMER = "Flags are reasons to read a clause. They are not legal conclusions."


def _emit(obj) -> None:
    """Print JSON to stdout (never through rich, so agents can parse it)."""
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


def _json_mode() -> None:
    """Send progress bars and messages to stderr so stdout holds only JSON."""
    global console
    console = Console(stderr=True)


def _bill_summary(b: dict) -> dict:
    stage = b["progress"][-1] if b["progress"] else None
    return {
        "id": b["id"],
        "title": b["title"],
        "type": b["type"],
        "sponsor_or_portfolio": b["who"],
        "originating_house": b["house"],
        "status": b["status"],
        "score": b["score"],
        "unread": not b["seen"],
        "latest_stage": stage,
        "last_activity": b["activity"],
        "flags": sorted({h["rule"] for h in b["hits"] or []}),
        "url": b["url"],
    }


def home() -> Path:
    return Path(os.environ.get("BILLWATCH_HOME", Path.home() / ".local/share/billwatch"))


def _store() -> Store:
    return Store(home() / "billwatch.db")


def _client() -> aph.Client:
    return aph.Client(home() / "cache")


def _bill_id(raw: str) -> str:
    raw = raw.strip().lower()
    return raw if raw[:1] in "rs" else f"r{raw}"


# --------------------------------------------------------------------- fetch


@app.command()
def fetch(
    days: Annotated[int, typer.Option(help="Take new bills introduced in the last N days.")] = 30,
    recheck: Annotated[
        bool,
        typer.Option(
            help="Also re-read every stored bill still before Parliament, for stage changes."
        ),
    ] = True,
    inquiries: Annotated[
        bool, typer.Option(help="Also refresh committee inquiries and submission deadlines.")
    ] = True,
    limit: Annotated[int, typer.Option(help="Stop after this many bills (0 = no limit).")] = 0,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """Get new bills, stage changes and inquiry deadlines from APH, and analyse new text.

    The APH feed date is the date a bill was created, so the feed only shows new bills.
    Stage changes come from re-reading the page of each stored bill that is still active.
    """
    if json_:
        _json_mode()
    store, client, rules = _store(), _client(), analyse.load_rules(home())
    with console.status("Reading the APH bills feed…"):
        feed = client.feed()

    floor = datetime.now(UTC) - timedelta(days=days)
    todo: dict[str, tuple[str, str | None, dict | None]] = {}
    for item in feed:
        known = store.get(item.id)
        created = item.updated.astimezone(UTC).isoformat()
        if known is None and item.updated >= floor:
            todo[item.id] = (item.title, created, None)
    if recheck:
        for known in store.query():
            if _active(known["status"]) and known["id"] not in todo:
                todo[known["id"]] = (known["title"], known["updated"], known)
    items = list(todo.items())[: limit or None]
    changes = []
    for bill_id, (title, created, known) in track(
        items, description=f"Checking {len(items)} bills…", console=console
    ):
        try:
            change = _process(store, client, rules, bill_id, title, created, known)
        except Exception as exc:  # noqa: BLE001 - one bad bill must not stop the run
            console.print(f"[red]{bill_id}[/] {title}: {exc}")
            continue
        if change:
            changes.append((bill_id, change))

    if inquiries:
        for bill_id, note in _refresh_inquiries(store, client):
            changes.append((bill_id, note))

    if json_:
        _emit(
            {
                "checked_bills": len(items),
                "changes": [{**_bill_summary(store.get(i)), "change": c} for i, c in changes],
                "deadlines_next_14_days": [_inquiry_json(store, i) for i in _soon(store)],
            }
        )
        return
    if changes:
        _summary(store, changes)
    else:
        console.print(f"Checked {len(items)} bills. No new bills, stage changes or inquiries.")
    _deadline_hint(store)


def _refresh_inquiries(store, client, force: bool = False) -> list[tuple[str, str]]:
    """Read the Current Inquiries list and the pages of new or still-open inquiries.

    A page is read again at most once every 20 hours, and only while submissions may
    still be open (dates and extensions change). Returns notes for linked stored bills.
    """
    with console.status("Reading committee inquiries…"):
        listing = client.inquiries()
    store.set_current_inquiries([k for k, _ in listing])
    now = datetime.now(UTC)
    today = now.date().isoformat()
    todo = []
    for key, title in listing:
        known = store.inquiry(key)
        stale = known is None or now - datetime.fromisoformat(known["checked"]) > timedelta(
            hours=20
        )
        open_ = known is None or known["closes"] is None or known["closes"] >= today
        open_ = open_ or "accepting" in (known["status"] or "").lower()
        if force or known is None or (stale and open_):
            todo.append((key, title, known))

    titles = store.titles()
    notes = []
    for key, title, known in track(
        todo, description=f"Checking {len(todo)} inquiries…", console=console
    ):
        try:
            inq = client.inquiry(key)
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the run
            console.print(f"[red]inquiry {key}[/] {title}: {exc}")
            continue
        bills = list(inq.bills)
        bills += [b for b in links.match_bills(inq.title or title, titles) if b not in bills]
        row = {
            **asdict(inq),
            "title": inq.title or title,
            "bills": bills,
            "current": 1,
            "first_seen": now.isoformat(),
            "checked": now.isoformat(),
        }
        store.upsert_inquiry(row)
        if inq.closes and inq.closes >= today and (known is None or known["closes"] != inq.closes):
            for bid in bills:
                if store.get(bid):
                    store.mark_seen([bid], seen=False)
                    notes.append((bid, f"inquiry: submissions close {_human(inq.closes)}"))
    relink_inquiries(store)
    return notes


def relink_inquiries(store) -> int:
    """Add title matches to every stored inquiry (no network). Returns links added."""
    titles = store.titles()
    added = 0
    for inq in store.inquiries(current_only=False):
        new = [b for b in links.match_bills(inq["title"], titles) if b not in inq["bills"]]
        if new:
            store.upsert_inquiry({**inq, "bills": inq["bills"] + new})
            added += len(new)
    return added


def _human(iso: str | None) -> str:
    if not iso:
        return "–"
    d = datetime.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"  # no "%-d": it does not work on Windows


def _days_left(iso: str | None) -> int | None:
    if not iso:
        return None
    return (datetime.fromisoformat(iso).date() - datetime.now(UTC).date()).days


def _soon(store, days: int = 14) -> list[dict]:
    return [
        i
        for i in store.inquiries()
        if i["bills"] and (d := _days_left(i["closes"])) is not None and 0 <= d <= days
    ]


def _inquiry_json(store, i: dict) -> dict:
    bills = []
    for bid in i["bills"]:
        b = store.get(bid)
        bills.append(
            {"id": bid, "title": b["title"] if b else None, "score": b["score"] if b else None}
        )
    return {
        "title": i["title"],
        "url": i["url"],
        "committee": i["committee"],
        "chamber": i["chamber"],
        "status": i["status"],
        "referred": i["referred"],
        "submissions_close": i["closes"],
        "days_left": _days_left(i["closes"]),
        "reporting_date": i["reports"],
        "bills": bills,
    }


def _deadline_hint(store) -> None:
    soon = _soon(store)
    if soon:
        console.print(
            f"[bold yellow]{len(soon)} bill inquiries close for submissions in the next 14 days.[/]"
            " Run [bold]billwatch deadlines[/]."
        )


def _active(status: str | None) -> bool:
    """True while a bill can still change: before a House, or passed and waiting for assent."""
    return not status or status.startswith("Before") or "passed" in status.lower()


def _process(store, client, rules, bill_id, title, updated, known) -> str | None:
    """Fetch one bill page, analyse new documents, store it. Returns what changed."""
    page = client.page(bill_id)
    progress = [asdict(s) for s in page.progress]
    fields = page.fields
    bill = {
        "id": bill_id,
        "title": page.title or title,
        "type": fields.get("Type"),
        "who": fields.get("Portfolio") or fields.get("Sponsor(s)"),
        "house": fields.get("Originating house"),
        "status": fields.get("Status"),
        "summary": page.summary,
        "url": page.url,
        "updated": updated,
        "first_seen": datetime.now(UTC).isoformat(),
        "progress": progress,
        "activity": _activity(progress),
        "bill_doc": page.bill_doc,
        "em_doc": page.em_doc,
    }

    new_docs = known is None or (known["bill_doc"], known["em_doc"]) != (page.bill_doc, page.em_doc)

    store.upsert(bill)
    had_versions = bool(store.versions(bill_id))
    new_texts = _sync_versions(store, client, rules, page)
    if new_docs or known.get("analysed") is None:
        store.upsert({**bill, **_analyse_stored(store, rules, page.bill_doc, page.em_doc)})

    change = None
    if known is None:
        change = "new"
    elif new_texts and had_versions:
        change = "; ".join(new_texts)
    elif new_docs:
        change = "new text"
    elif known["progress"] != progress and progress:
        change = progress[-1]["event"]
    if change:
        store.mark_seen([bill_id], seen=False)
    return change


def _sync_versions(store, client, rules, page: aph.BillPage) -> list[str]:
    """Download and store every document version we do not have yet.

    Returns a short note for each new bill text that follows an earlier one,
    e.g. "third-reps: 4 clauses changed, +1 flag".
    """
    notes = []
    for ord_, v in enumerate(page.versions):
        if store.version(v.url):
            continue
        data = client.download(v.url)
        paras = docx.paragraphs(data)
        parts = clauses.split(paras) if v.kind == "bill" else clauses.em_chunks(paras)
        previous = store.versions(page.id, "bill") if v.kind == "bill" else []
        vid = store.add_version(
            {
                "bill_id": page.id,
                "kind": v.kind,
                "label": v.label,
                "ord": ord_,
                "url": v.url,
                "sha256": hashlib.sha256(data).hexdigest(),
                "fetched": datetime.now(UTC).isoformat(),
            },
            [_chunk(c) for c in parts],
        )
        if v.kind == "bill":
            store.replace_headings(vid, clauses.headings(paras))
        if previous:
            old = store.chunks(previous[-1]["id"])
            cmp = diff.compare(old, [_chunk(c) for c in parts], rules)
            n = cmp.counts()
            note = f"{v.label}: {n['changed'] + n['added'] + n['removed']} clauses changed"
            if cmp.gained or cmp.lost:
                note += f", +{len(cmp.gained)}/-{len(cmp.lost)} flags"
            notes.append(note)
    return notes


def _chunk(c: clauses.Clause) -> dict:
    text = re.sub(r"\s+", " ", c.text).strip()
    return {
        "ref": c.ref,
        "heading": c.heading,
        "location": c.location,
        "text": text,
        "sha256": hashlib.sha256(f"{c.heading}\n{text}".encode()).hexdigest(),
    }


def _activity(progress: list[dict]) -> str | None:
    """ISO date of the latest stage, e.g. "26 Nov 2026" -> "2026-11-26"."""
    dates = []
    for stage in progress:
        try:
            dates.append(datetime.strptime(stage["date"], "%d %b %Y").date().isoformat())
        except ValueError:
            continue
    return max(dates) if dates else None


def _analyse_stored(store, rules, bill_doc, em_doc) -> dict:
    """Analyse a bill from the clauses stored in the database (no download, no cache).

    The database alone is enough, so a copy seeded from a snapshot can re-run the rules.
    """
    hits, rights = [], None
    bill_v = store.version(bill_doc) if bill_doc else None
    em_v = store.version(em_doc) if em_doc else None
    if bill_v:
        hits = analyse.flag(diff._clauses(store.chunks(bill_v["id"])), rules)
    if em_v:
        rights = analyse.rights(_em_paragraphs(store.chunks(em_v["id"])))
    return {
        "hits": analyse.as_dicts(hits),
        "rights": analyse.as_dicts(rights) if rights is not None else None,
        "score": analyse.score(hits, rules, rights),
        "analysed": datetime.now(UTC).isoformat() if bill_v else None,
    }


def _em_paragraphs(chunks: list[dict]) -> list[str]:
    """EM chunks back to a paragraph list: each new heading, then the chunk text."""
    out, last = [], None
    for c in chunks:
        if c["heading"] and c["heading"] != last:
            out.append(c["heading"])
            last = c["heading"]
        out.append(c["text"])
    return out


def _summary(store, changes):
    rows = sorted(((store.get(i), c) for i, c in changes), key=lambda x: -(x[0]["score"] or 0))
    table = _table(f"{len(rows)} new or changed bills")
    table.add_column("Change", style="magenta")
    for bill, change in rows:
        _row(table, bill, extra=change)
    console.print(table)
    console.print("Run [bold]billwatch show <id>[/] to read the flags for a bill.")


# ---------------------------------------------------------------------- list


@app.command("list")
def list_(
    days: Annotated[
        int, typer.Option(help="Bills introduced or with a stage in the last N days.")
    ] = 30,
    unread: Annotated[
        bool, typer.Option("--unread", help="Only bills you have not opened since they changed.")
    ] = False,
    min_score: Annotated[int, typer.Option(help="Hide bills below this score.")] = 0,
    flag: Annotated[
        str | None, typer.Option(help="Only bills with this rule id (see `billwatch rules`).")
    ] = None,
    limit: Annotated[int, typer.Option(help="Show at most this many rows.")] = 40,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """List stored bills, highest score first."""
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat() if days else None
    bills = [
        b
        for b in _store().query(since=since, unseen=unread)
        if (b["score"] or 0) >= min_score
        and (not flag or any(h["rule"] == flag for h in b["hits"] or []))
    ]
    bills.sort(key=lambda b: b["activity"] or b["updated"] or "", reverse=True)
    bills.sort(key=lambda b: -(b["score"] or 0))
    if json_:
        _emit({"count": len(bills), "bills": [_bill_summary(b) for b in bills[:limit]]})
        return
    table = _table(f"{len(bills)} bills" + (f" (showing {limit})" if len(bills) > limit else ""))
    for b in bills[:limit]:
        _row(table, b)
    console.print(table)


def _table(title: str) -> Table:
    table = Table(title=title, title_justify="left", show_lines=False)
    table.add_column("", width=1)
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Score", justify="right")
    table.add_column("Bill", overflow="fold", ratio=3)
    table.add_column("Latest stage", ratio=2)
    table.add_column("Top flags", ratio=2, style="yellow")
    return table


def _row(table: Table, b: dict, extra: str | None = None) -> None:
    labels = _labels()
    top = sorted({h["rule"] for h in b["hits"] or []}, key=lambda r: -labels.get(r, ("", 0))[1])
    stage = b["progress"][-1] if b["progress"] else None
    who = f"\n[dim]{b['type'] or ''} · {b['who'] or ''}[/]" if b["who"] else ""
    cells = [
        "[bold green]●[/]" if not b["seen"] else "",
        b["id"],
        "–" if b["score"] is None else str(b["score"]),
        f"{b['title']}{who}",
        f"{stage['event']}\n[dim]{stage['date']} · {_short(stage['chamber'])}[/]" if stage else "",
        ", ".join(top[:3]) + (f" +{len(top) - 3}" if len(top) > 3 else ""),
    ]
    if extra is not None:
        cells.append(extra)
    table.add_row(*cells)


def _short(chamber: str) -> str:
    return {"House of Representatives": "House"}.get(chamber, chamber)


def _labels() -> dict[str, tuple[str, int]]:
    return {r.id: (r.label, r.weight) for r in analyse.load_rules(home())}


# ---------------------------------------------------------------------- show


@app.command()
def show(
    bill_id: Annotated[str, typer.Argument(help="Bill id, e.g. r7454 or s1532.")],
    markdown: Annotated[
        bool, typer.Option("--markdown", help="Print raw Markdown (to paste or save).")
    ] = False,
    per_rule: Annotated[int, typer.Option(help="Clauses to quote per flag.")] = 4,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """Show one bill: progress, inquiries, the rights the EM says it limits, and every flag.

    Marks the bill as read, except with --json (an agent should run `read` after it reports).
    """
    store = _store()
    b = store.get(_bill_id(bill_id))
    if not b:
        raise typer.BadParameter(
            f"{bill_id} is not stored. Run `billwatch fetch` or `billwatch add {bill_id}`."
        )
    if json_:
        _emit(_bill_json(store, b))
        return
    text = render(b, per_rule)
    console.print(text if markdown else Markdown(text), soft_wrap=markdown)
    store.mark_seen([b["id"]])


def _bill_json(store, b: dict) -> dict:
    rules = {r.id: r for r in analyse.load_rules(home())}

    def order(h):
        rule = rules.get(h["rule"])
        return (-(rule.weight if rule else 0), h["rule"], _rank(h, rule))

    flags = []
    for h in sorted(b["hits"] or [], key=order):
        rule = rules.get(h["rule"])
        flags.append(
            {
                "rule": h["rule"],
                "label": rule.label if rule else h["rule"],
                "why": rule.why if rule else "",
                "weight": rule.weight if rule else 0,
                "ref": h["ref"],
                "heading": h["heading"],
                "location": h["location"],
                "quote": h["snippet"],
            }
        )
    return {
        **_bill_summary(b),
        "summary": b["summary"],
        "progress": b["progress"],
        "inquiries": [_inquiry_json(store, i) for i in store.inquiries_for(b["id"])],
        "rights_in_statement_of_compatibility": b["rights"],
        "flags": flags,
        "versions": [
            {"kind": v["kind"], "label": v["label"], "fetched": v["fetched"], "url": v["url"]}
            for v in store.versions(b["id"])
        ],
        "disclaimer": DISCLAIMER,
    }


def render(b: dict, per_rule: int = 4) -> str:
    rules = {r.id: r for r in analyse.load_rules(home())}
    out = [f"# {b['title']} ({b['id']})", ""]
    meta = " · ".join(x for x in (b["type"], b["who"], b["house"], b["status"]) if x)
    out += [meta, "", f"<{b['url']}>", ""]
    if b["summary"]:
        out += ["## Summary", "", b["summary"], ""]

    if b["progress"]:
        out += ["## Progress", ""]
        out += [f"- {s['date']}: {s['event']} ({_short(s['chamber'])})" for s in b["progress"]]
        out.append("")

    inqs = _store().inquiries_for(b["id"])
    if inqs:
        out += ["## Committee inquiries", ""]
        for i in sorted(inqs, key=lambda i: i["closes"] or "", reverse=True):
            left = _days_left(i["closes"])
            when = (
                f"submissions close **{_human(i['closes'])}**"
                + (f" ({left} days left)" if left is not None and left >= 0 else " (closed)")
                if i["closes"]
                else "no closing date published"
            )
            out.append(
                f"- {i['committee']}: {when}; report due {_human(i['reports'])}. "
                f"Status: {i['status'] or 'unknown'}. <{i['url']}>"
            )
        out.append("")

    out += ["## Rights the government says this bill engages", ""]
    if b["rights"] is None:
        out += ["_No Statement of Compatibility found (no EM, or not yet analysed)._", ""]
    elif not b["rights"]:
        out += ["The EM says the bill does not engage any human rights.", ""]
    else:
        out.append("From the Statement of Compatibility in the explanatory memorandum:")
        out.append("")
        for r in sorted(b["rights"], key=lambda r: (not r["limited"], -r["mentions"])):
            tag = "**limits**" if r["limited"] else "engages"
            out.append(f"- {r['name']}: {tag} ({r['mentions']} mentions)")
        out.append("")

    hits = b["hits"] or []
    out += [f"## Flags (score {b['score'] if b['score'] is not None else '–'})", ""]
    if b["analysed"] is None:
        out += ["_No bill text analysed yet._", ""]
    elif not hits:
        out += ["No rule matched.", ""]
    by_rule: dict[str, list[dict]] = {}
    for h in hits:
        by_rule.setdefault(h["rule"], []).append(h)
    order = sorted(by_rule, key=lambda r: (-(rules[r].weight if r in rules else 0), r))
    for rid in order:
        rule = rules.get(rid)
        group = sorted(by_rule[rid], key=lambda h: _rank(h, rule))
        out += [f"### {rule.label if rule else rid} ({len(group)})", ""]
        if rule:
            out += [f"_{rule.why}_", ""]
        for h in group[:per_rule]:
            where = f", {h['location']}" if h["location"] else ""
            out.append(f"- **{h['ref']}** {h['heading']}{where}")
            out.append(f"  > {h['snippet']}")
        if len(group) > per_rule:
            out.append(f"- Also: {', '.join(h['ref'] for h in group[per_rule:])}")
        out.append("")
    out.append(f"_{DISCLAIMER}_")
    return "\n".join(out)


def _rank(hit: dict, rule: analyse.Rule | None) -> int:
    """Clauses whose heading matches the rule first; outlines and definitions last."""
    heading = hit["heading"]
    if rule and any(p.search(heading) for p in rule.patterns):
        return 0
    if re.search(r"simplified outline|definitions|^objects", heading, re.IGNORECASE):
        return 2
    return 1


# ------------------------------------------------------------ other commands


@app.command()
def add(bill_ids: Annotated[list[str], typer.Argument(help="Bill ids to fetch now, e.g. r7454.")]):
    """Fetch and analyse specific bills, even if they are older than the fetch window."""
    store, client, rules = _store(), _client(), analyse.load_rules(home())
    for raw in bill_ids:
        bid = _bill_id(raw)
        known = store.get(bid)
        with console.status(f"Fetching {bid}…"):
            _process(store, client, rules, bid, bid, known["updated"] if known else None, known)
        b = store.get(bid)
        console.print(f"[cyan]{bid}[/] {b['title']}  score {b['score']}")


@app.command("analyse")
def analyse_(
    bill_ids: Annotated[list[str] | None, typer.Argument(help="Bill ids. Omit with --all.")] = None,
    all_: Annotated[bool, typer.Option("--all", help="Re-analyse every stored bill.")] = False,
):
    """Re-run the rules on stored bills (for example after you edit rules.yaml). Offline."""
    store, rules = _store(), analyse.load_rules(home())
    ids = store.all_ids() if all_ else [_bill_id(i) for i in bill_ids or []]
    if not ids:
        raise typer.BadParameter("Give bill ids or --all.")
    for bid in track(ids, description="Analysing…", console=console):
        b = store.get(bid)
        if b:
            store.upsert(
                {
                    "id": bid,
                    "title": b["title"],
                    "first_seen": b["first_seen"],
                    **_analyse_stored(store, rules, b["bill_doc"], b["em_doc"]),
                }
            )
    console.print(f"Analysed {len(ids)} bills.")


@app.command()
def read(
    bill_ids: Annotated[list[str] | None, typer.Argument(help="Bill ids to mark as read.")] = None,
    all_: Annotated[bool, typer.Option("--all", help="Mark every bill as read.")] = False,
    unread: Annotated[bool, typer.Option("--unread", help="Mark as unread instead.")] = False,
):
    """Mark bills as read (or unread). `show` marks a bill as read automatically."""
    store = _store()
    ids = store.all_ids() if all_ else [_bill_id(i) for i in bill_ids or []]
    n = store.mark_seen(ids, seen=not unread)
    console.print(f"Marked {n} bills as {'unread' if unread else 'read'}.")


@app.command()
def rules():
    """List the flag rules and their weights."""
    source = home() / "rules.yaml"
    table = Table(
        title=f"Rules ({source if source.exists() else 'packaged default'})", title_justify="left"
    )
    for col in ("ID", "Weight", "Label", "Why"):
        table.add_column(col)
    for r in analyse.load_rules(home()):
        table.add_row(r.id, str(r.weight), r.label, r.why)
    console.print(table)


@app.command("diff")
def diff_(
    bill_id: Annotated[str, typer.Argument(help="Bill id, e.g. r7238.")],
    old: Annotated[str | None, typer.Option("--from", help="Older version label.")] = None,
    new: Annotated[str | None, typer.Option("--to", help="Newer version label.")] = None,
    limit: Annotated[int, typer.Option(help="Changed clauses to print in full (0 = all).")] = 15,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """Compare two versions of a bill's text: flags gained or lost, then clause changes."""
    store = _store()
    bid = _bill_id(bill_id)
    versions = store.versions(bid, "bill")
    labels = [v["label"] for v in versions]
    if len(versions) < 2 and not (old and new):
        console.print(
            f"{bid} has {len(versions)} stored version(s): {', '.join(labels) or 'none'}."
        )
        return
    by_label = {v["label"]: v for v in versions}
    try:
        a = by_label[old] if old else versions[-2]
        b = by_label[new] if new else versions[-1]
    except KeyError as exc:
        raise typer.BadParameter(f"No version {exc}. Stored: {', '.join(labels)}") from exc

    cmp = diff.compare(store.chunks(a["id"]), store.chunks(b["id"]), analyse.load_rules(home()))
    bill = store.get(bid)
    if json_:
        _emit(
            {
                "bill": bid,
                "title": bill["title"] if bill else None,
                "from": a["label"],
                "to": b["label"],
                "counts": cmp.counts(),
                "flags_gained": [_hit_json(h) for h in cmp.gained],
                "flags_lost": [_hit_json(h) for h in cmp.lost],
                "changes": [asdict(c) for c in cmp.changes],
                "disclaimer": DISCLAIMER,
            }
        )
        return
    n = cmp.counts()
    console.rule(f"{bill['title'] if bill else bid}: {a['label']} → {b['label']}")
    console.print(
        f"{n['changed']} changed, [green]{n['added']} added[/], [red]{n['removed']} removed[/]"
    )

    labels_ = _labels()
    for title, hits, style in (
        ("Flags gained", cmp.gained, "green"),
        ("Flags lost", cmp.lost, "red"),
    ):
        if hits:
            console.print(f"\n[bold {style}]{title} ({len(hits)})[/]")
            for h in hits:
                console.print(
                    f"  [{style}]{labels_.get(h.rule, (h.rule, 0))[0]}[/]: "
                    f"[cyan]{h.ref}[/] {h.heading}"
                )

    for shown, c in enumerate(cmp.changes):
        if limit and shown >= limit:
            console.print(f"\n… {len(cmp.changes) - shown} more. Use --limit 0 to see all.")
            break
        console.print(f"\n[bold]{c.kind.upper()}[/] [cyan]{c.ref}[/] {c.heading}")
        if c.kind == "changed":
            parts = []
            for tag, text in diff.words(c.old, c.new):
                text = text.replace("[", r"\[")
                parts.append(
                    {"del": f"[red strike]{text}[/]", "ins": f"[green]{text}[/]"}.get(tag, text)
                )
            console.print("  " + " ".join(parts))
        else:
            body = (c.new or c.old)[:300].replace("[", r"\[")
            console.print(f"  [dim]{body}{'…' if len(c.new or c.old) > 300 else ''}[/]")


def _hit_json(h: analyse.Hit) -> dict:
    labels = _labels()
    return {
        "rule": h.rule,
        "label": labels.get(h.rule, (h.rule, 0))[0],
        "ref": h.ref,
        "heading": h.heading,
        "location": h.location,
        "quote": h.snippet,
    }


@app.command()
def backfill(
    since: Annotated[
        str, typer.Option(help="Take bills created on or after this date (YYYY-MM-DD).")
    ] = "2025-07-22",
    limit: Annotated[int, typer.Option(help="Stop after this many bills (0 = no limit).")] = 0,
):
    """Store every bill (all versions) created since a date. Default: the 48th Parliament.

    Safe to stop and run again: bills and versions already stored are skipped.
    At one request a second, a Parliament takes about 20 to 40 minutes.
    """
    store, client, rules = _store(), _client(), analyse.load_rules(home())
    floor = datetime.fromisoformat(since).replace(tzinfo=UTC)
    todo: dict[str, tuple[str, str | None]] = {}
    page = 0
    while True:
        with console.status(f"Reading feed page {page}…"):
            items = client.feed(page)
        for item in items:
            if item.updated >= floor and store.get(item.id) is None:
                todo[item.id] = (item.title, item.updated.astimezone(UTC).isoformat())
        if not items or items[-1].updated < floor:
            break
        page += 1
    # Bills stored before version history existed.
    for bid in store.without_versions():
        b = store.get(bid)
        todo.setdefault(bid, (b["title"], b["updated"]))

    items_ = list(todo.items())[: limit or None]
    console.print(f"{len(items_)} bills to store.")
    failed = 0
    for bid, (title, created) in track(items_, description="Backfilling…", console=console):
        try:
            _process(store, client, rules, bid, title, created, store.get(bid))
        except Exception as exc:  # noqa: BLE001 - one bad bill must not stop the run
            failed += 1
            console.print(f"[red]{bid}[/] {title}: {exc}")
    console.print(f"Done. {len(items_) - failed} stored, {failed} failed.")


@app.command()
def reindex():
    """Split every stored version into chunks again, from the cache (after a parser change)."""
    store, client = _store(), _client()
    versions = store.all_versions()
    for v in track(versions, description="Reindexing…", console=console):
        paras = docx.paragraphs(client.download(v["url"]))
        parts = clauses.split(paras) if v["kind"] == "bill" else clauses.em_chunks(paras)
        store.replace_chunks(v["id"], [_chunk(c) for c in parts])
        if v["kind"] == "bill":
            store.replace_headings(v["id"], clauses.headings(paras))
    console.print(f"Reindexed {len(versions)} versions. Run `billwatch analyse --all` next.")


@app.command()
def gained(
    limit: Annotated[int, typer.Option(help="Show at most this many bills.")] = 30,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """Bills that gained flags between the text as introduced and the latest text.

    These are powers added by amendment, often late and with less attention.
    """
    store, rules = _store(), analyse.load_rules(home())
    labels = {r.id: r.label for r in rules}
    rows = []
    for bid in store.amended():
        vs = store.versions(bid, "bill")
        cmp = diff.compare(store.chunks(vs[0]["id"]), store.chunks(vs[-1]["id"]), rules)
        if cmp.gained:
            rows.append((store.get(bid), vs[0]["label"], vs[-1]["label"], cmp.gained))
    rows.sort(key=lambda r: (-len({h.rule for h in r[3]}), -len(r[3])))
    if json_:
        _emit(
            {
                "amended_bills": len(store.amended()),
                "bills": [
                    {
                        **_bill_summary(b),
                        "from": f,
                        "to": t,
                        "flags_gained": [_hit_json(h) for h in hits],
                    }
                    for b, f, t, hits in rows[:limit]
                ],
                "disclaimer": DISCLAIMER,
            }
        )
        return

    table = Table(
        title=f"{len(rows)} of {len(store.amended())} amended bills gained flags",
        title_justify="left",
    )
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Bill", ratio=2, overflow="fold")
    table.add_column("Versions", no_wrap=True)
    table.add_column("Flags gained (clause)", ratio=3, overflow="fold")
    for b, first, last, hits in rows[:limit]:
        flags = "\n".join(f"[yellow]{labels.get(h.rule, h.rule)}[/]: {h.ref}" for h in hits[:6])
        if len(hits) > 6:
            flags += f"\n+{len(hits) - 6} more"
        table.add_row(b["id"], f"{b['title']}\n[dim]{b['status']}[/]", f"{first}\n→ {last}", flags)
    console.print(table)
    console.print(
        f"Run [bold]billwatch diff <id> --from <first> --to <last>[/] for the text. {DISCLAIMER}"
    )


@app.command()
def deadlines(
    all_: Annotated[
        bool, typer.Option("--all", help="Include closed and topic inquiries.")
    ] = False,
    days: Annotated[int, typer.Option(help="Only deadlines in the next N days (0 = any).")] = 0,
    refresh: Annotated[bool, typer.Option(help="Read the inquiry pages from APH first.")] = False,
    json_: Annotated[
        bool, typer.Option("--json", help="JSON output for agents and scripts.")
    ] = False,
):
    """Committee inquiries open for submissions, soonest first, with the linked bill's score.

    By default: only inquiries into bills, with submissions still open.
    """
    if json_:
        _json_mode()
    store = _store()
    if refresh:
        _refresh_inquiries(store, _client(), force=True)
    rows = []
    for i in store.inquiries():
        left = _days_left(i["closes"])
        accepting = "accepting" in (i["status"] or "").lower()
        is_open = (left is not None and left >= 0) or (left is None and accepting)
        if not all_ and not (i["bills"] and is_open):
            continue
        if days and (left is None or left > days):
            continue
        rows.append((left if left is not None else 10_000, i))
    rows.sort(key=lambda r: r[0])
    if json_:
        _emit({"count": len(rows), "inquiries": [_inquiry_json(store, i) for _, i in rows]})
        return

    table = Table(title=f"{len(rows)} inquiries", title_justify="left")
    table.add_column("Submissions close", no_wrap=True)
    table.add_column("Inquiry", ratio=3, overflow="fold")
    table.add_column("Bill", no_wrap=True)
    table.add_column("Score", justify="right")
    table.add_column("Committee / status", ratio=2, overflow="fold")
    for left, i in rows:
        if i["closes"] is None:
            when = "[dim]not published[/]"
        elif left < 0:
            when = f"[dim]{_human(i['closes'])} (closed)[/]"
        else:
            colour = "red" if left <= 7 else "yellow" if left <= 21 else "green"
            when = f"[{colour}]{_human(i['closes'])}[/]\n[dim]{left} days left[/]"
        scores = []
        for bid in i["bills"]:
            b = store.get(bid)
            scores.append("?" if b is None or b["score"] is None else str(b["score"]))
        table.add_row(
            when,
            f"{i['title']}\n[dim]{i['url']}[/]",
            "\n".join(i["bills"]) or "–",
            "\n".join(scores),
            f"{i['committee']}\n[dim]{i['status']}[/]",
        )
    console.print(table)
    console.print("Run [bold]billwatch show <bill>[/] for the flags before you write a submission.")


# ------------------------------------------------------------------ snapshots

SNAPSHOT_URL = "https://github.com/nospi/billwatch/releases/latest/download/billwatch.db.gz"


@app.command()
def snapshot(
    out: Annotated[Path, typer.Option(help="Folder for the snapshot files.")] = Path("dist"),
):
    """Write a compressed copy of the database, with a SHA-256 file and a manifest.

    Publish the three files as a GitHub release so new users can `seed` from them.
    """
    import gzip
    import shutil
    import sqlite3

    out.mkdir(parents=True, exist_ok=True)
    raw = out / "billwatch.db"
    raw.unlink(missing_ok=True)
    src = sqlite3.connect(home() / "billwatch.db")
    src.execute("VACUUM INTO ?", (str(raw),))  # a clean, consistent copy
    src.close()
    gz = out / "billwatch.db.gz"
    with raw.open("rb") as f_in, gzip.open(gz, "wb", compresslevel=9) as f_out:
        shutil.copyfileobj(f_in, f_out)
    raw.unlink()
    digest = hashlib.sha256(gz.read_bytes()).hexdigest()
    (out / "billwatch.db.gz.sha256").write_text(f"{digest}  billwatch.db.gz\n")

    store = _store()
    q = store.db.execute
    manifest = {
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "bills": q("SELECT COUNT(*) FROM bills").fetchone()[0],
        "versions": q("SELECT COUNT(*) FROM versions").fetchone()[0],
        "chunks": q("SELECT COUNT(*) FROM chunks").fetchone()[0],
        "inquiries": q("SELECT COUNT(*) FROM inquiries").fetchone()[0],
        "latest_activity": q("SELECT MAX(activity) FROM bills").fetchone()[0],
        "sha256": digest,
        "attribution": "Bill text and explanatory memoranda: Parliament of Australia website, "
        "CC BY-NC-ND 4.0. Copied unchanged for non-commercial use.",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    size = gz.stat().st_size / 1e6
    console.print(f"Wrote {gz} ({size:.1f} MB), {gz}.sha256 and {out / 'manifest.json'}.")
    console.print(json.dumps({k: v for k, v in manifest.items() if k != "attribution"}))


@app.command()
def seed(
    url: Annotated[
        str,
        typer.Option(
            help="Snapshot URL (.db.gz). A .sha256 file must be next to it.",
            envvar="BILLWATCH_SEED_URL",
        ),
    ] = SNAPSHOT_URL,
    force: Annotated[bool, typer.Option(help="Replace a database that already has bills.")] = False,
    if_empty: Annotated[
        bool, typer.Option("--if-empty", help="Do nothing (exit 0) if the database has bills.")
    ] = False,
):
    """Start from a published snapshot of the database, not from an empty one.

    Downloads from GitHub (not from APH), checks the SHA-256, and installs it. Then run
    `billwatch fetch` to get what changed after the snapshot.
    """
    import gzip
    import sqlite3

    import httpx

    db = home() / "billwatch.db"
    if db.exists() and not force:
        n = sqlite3.connect(db).execute("SELECT COUNT(*) FROM bills").fetchone()[0]
        if n:
            if if_empty:
                raise typer.Exit(0)
            console.print(f"{db} already has {n} bills. Use --force to replace it.")
            raise typer.Exit(1)

    with httpx.Client(follow_redirects=True, timeout=300) as http:
        with console.status("Downloading the checksum…"):
            sha = http.get(url + ".sha256")
            sha.raise_for_status()
        expected = sha.text.split()[0].strip().lower()
        with console.status(f"Downloading the snapshot from {url}…"):
            resp = http.get(url)
            resp.raise_for_status()
    actual = hashlib.sha256(resp.content).hexdigest()
    if actual != expected:
        console.print(
            f"[red]Checksum mismatch.[/] Expected {expected}, got {actual}. Not installed."
        )
        raise typer.Exit(1)

    db.parent.mkdir(parents=True, exist_ok=True)
    tmp = db.with_suffix(".seeding")
    tmp.write_bytes(gzip.decompress(resp.content))
    check = sqlite3.connect(tmp)
    ok = check.execute("PRAGMA quick_check").fetchone()[0]
    check.execute("UPDATE bills SET seen = 1")  # only changes after the snapshot show as unread
    check.commit()
    check.close()
    if ok != "ok":
        tmp.unlink()
        console.print(f"[red]The snapshot failed its integrity check ({ok}). Not installed.[/]")
        raise typer.Exit(1)
    tmp.replace(db)
    store = _store()  # applies any schema migrations
    n = store.db.execute("SELECT COUNT(*), MAX(activity) FROM bills").fetchone()
    console.print(
        f"Installed a snapshot with {n[0]} bills (latest activity {n[1]}). "
        "Run [bold]billwatch fetch[/] to get what changed since."
    )


@app.command("site")
def site_(
    out: Annotated[Path, typer.Option(help="Folder to write the site to (it is replaced).")] = Path(
        "site"
    ),
    base_url: Annotated[
        str, typer.Option(help="Public address of the site, for feeds and the sitemap.")
    ] = "https://billwatch-au.pages.dev",
    search: Annotated[
        bool, typer.Option(help="Build the search index (needs the 'site' extra: pagefind).")
    ] = True,
    analytics_src: Annotated[
        str,
        typer.Option(
            envvar="BILLWATCH_ANALYTICS_SRC",
            help="Umami script address (https://...). Off when empty.",
        ),
    ] = "",
    analytics_id: Annotated[
        str, typer.Option(envvar="BILLWATCH_ANALYTICS_ID", help="Umami website ID.")
    ] = "",
):
    """Build a static website from the database: bill reports, deadlines, feeds and JSON.

    Deploy the folder to any static host, e.g. `npx wrangler pages deploy site`.
    """
    from . import site as site_mod

    if bool(analytics_src) != bool(analytics_id):
        raise typer.BadParameter("Give both --analytics-src and --analytics-id, or neither.")
    analytics = (analytics_src, analytics_id) if analytics_src else None
    with console.status("Building the site…"):
        result = site_mod.build(
            _store(), analyse.load_rules(home()), out, base_url, search, analytics
        )
    console.print(
        f"Wrote {result['pages']} pages for {result['bills']} bills to {out}/. "
        + (
            "Search index built."
            if result["search"]
            else "[yellow]No search index[/] (install the 'site' extra: pagefind)."
        )
    )
