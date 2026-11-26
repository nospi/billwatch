"""billwatch command line."""

from __future__ import annotations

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

from . import analyse, aph, clauses, docx
from .store import Store

app = typer.Typer(
    help="Watch federal bills, flag coercive powers, and cite the clauses. Runs on demand.",
    no_args_is_help=True,
    add_completion=False,
)
console = Console()

DISCLAIMER = "Flags are reasons to read a clause. They are not legal conclusions."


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
    limit: Annotated[int, typer.Option(help="Stop after this many bills (0 = no limit).")] = 0,
):
    """Get new bills and stage changes from APH, download their text, and analyse them.

    The APH feed date is the date a bill was created, so the feed only shows new bills.
    Stage changes come from re-reading the page of each stored bill that is still active.
    """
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
    if not items:
        console.print("Nothing to check.")
        return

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

    if changes:
        _summary(store, changes)
    else:
        console.print(f"Checked {len(items)} bills. No new bills and no stage changes.")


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
    if new_docs or known.get("analysed") is None:
        bill.update(_analyse_docs(client, rules, page.bill_doc, page.em_doc))

    change = None
    if known is None:
        change = "new"
    elif new_docs:
        change = "new text"
    elif known["progress"] != progress and progress:
        change = progress[-1]["event"]
    if change:
        bill["seen"] = 0
    store.upsert(bill)
    return change


def _activity(progress: list[dict]) -> str | None:
    """ISO date of the latest stage, e.g. "26 Nov 2026" -> "2026-11-26"."""
    dates = []
    for stage in progress:
        try:
            dates.append(datetime.strptime(stage["date"], "%d %b %Y").date().isoformat())
        except ValueError:
            continue
    return max(dates) if dates else None


def _analyse_docs(client, rules, bill_doc, em_doc) -> dict:
    hits, rights = [], None
    if bill_doc:
        hits = analyse.flag(clauses.split(docx.paragraphs(client.download(bill_doc))), rules)
    if em_doc:
        rights = analyse.rights(docx.paragraphs(client.download(em_doc)))
    return {
        "hits": analyse.as_dicts(hits),
        "rights": analyse.as_dicts(rights) if rights is not None else None,
        "score": analyse.score(hits, rules, rights),
        "analysed": datetime.now(UTC).isoformat() if bill_doc else None,
    }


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
):
    """Show one bill: progress, the rights the EM says it limits, and every flag with its clause."""
    store = _store()
    b = store.get(_bill_id(bill_id))
    if not b:
        raise typer.BadParameter(
            f"{bill_id} is not stored. Run `billwatch fetch` or `billwatch add {bill_id}`."
        )
    text = render(b, per_rule)
    console.print(text if markdown else Markdown(text), soft_wrap=markdown)
    store.mark_seen([b["id"]])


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
    """Re-run the rules on stored bills (for example after you edit rules.yaml). Uses the cache."""
    store, client, rules = _store(), _client(), analyse.load_rules(home())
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
                    **_analyse_docs(client, rules, b["bill_doc"], b["em_doc"]),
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
