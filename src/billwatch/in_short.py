"""A short, factual summary of a bill, built only from stored facts.

Every sentence is a fixed pattern filled from data: the Act name in clause 1, the Acts
named in schedule headings, the bill's type and sponsor or portfolio, its progress
record, and billwatch's own checks. No free text and no AI model, so each sentence can
be checked against the data, and none of it copies or adapts APH's wording.
"""

from __future__ import annotations

import html
import re
from datetime import datetime

# "Example Act 2026", and budget bills: "Appropriation Act (No. 1) 2025-2026".
_ACT_NAME = re.compile(r"This Act is the (.+? Act(?: \(No\. \d+\))? \d{4}(?:-\d{4})?)")
_REPEAL = re.compile(r"(?i)^(repeal the (act|whole of the act)|the whole of the act)")
_HOUSES = {"House of Representatives": "the House of Representatives", "Senate": "the Senate"}


def e(value) -> str:
    return "" if value is None else html.escape(str(value), quote=True)


def person(name: str) -> str:
    """APH sponsor names: "HOGAN, Kevin, MP" -> "Kevin Hogan MP"; "BABET, Sen Ralph" -> "Sen Ralph Babet"."""
    parts = [p.strip() for p in name.split(",")]
    if len(parts) < 2 or not parts[0].isupper():
        return name
    surname = _surname(parts[0])
    first = parts[1]
    if first.startswith("Sen "):
        return f"Sen {first[4:]} {surname}"
    return " ".join(x for x in (first, surname, *parts[2:]) if x)


def _surname(caps: str) -> str:
    """ "MCGRATH" -> "McGrath", "O'BRIEN" -> "O'Brien", "SMITH-JONES" -> "Smith-Jones"."""
    name = caps.title()
    name = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), name)
    return re.sub(r"\bO'([a-z])", lambda m: "O'" + m.group(1).upper(), name)


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _act(name: str) -> str:
    return f"the <cite class='act-name'>{e(name)}</cite>"


def _list(names: list[str]) -> str:
    acts = [_act(n) for n in names]
    return acts[0] if len(acts) == 1 else ", ".join(acts[:-1]) + " and " + acts[-1]


def _date(text: str) -> str:
    """APH progress dates ("25 Mar 2026") in full ("25 March 2026")."""
    try:
        d = datetime.strptime(text, "%d %b %Y")
    except ValueError:
        return text
    return f"{d.day} {d:%B %Y}"


def structure(chunks: list[dict]) -> dict:
    """What the bill text does: makes a new Act or changes others, and how big it is."""
    body = [c for c in chunks if not c["ref"].startswith("Sch ")]
    items = [c for c in chunks if c["ref"].startswith("Sch ")]
    cl1 = next((c for c in chunks if c["ref"] == "cl 1"), None)
    m = _ACT_NAME.search(cl1["text"]) if cl1 else None
    changed = list(
        dict.fromkeys(c["location"].split(", ", 1)[1] for c in items if ", " in c["location"])
    )
    repealed = list(
        dict.fromkeys(
            c["location"].split(", ", 1)[1]
            for c in items
            if ", " in c["location"] and (_REPEAL.match(c["text"]) or _REPEAL.match(c["heading"]))
        )
    )
    return {
        # A new Act has its own clauses; an amending bill has about 3 and then schedules.
        "new_act": m.group(1) if m and (len(body) > 5 or not items) else None,
        "clauses": len(body),
        "items": len(items),
        "schedules": len({c["ref"].split(" item ")[0] for c in items}),
        "changed": [a for a in changed if a not in repealed],
        "repealed": repealed,
    }


def sentences(
    bill: dict,
    chunks: list[dict],
    status_plain: str,
    powers: list[tuple[str, int]],
    plain_names: dict[str, str],
    changed_link: str | None = None,
) -> list[str]:
    """The summary as HTML sentences. `powers` is [(rule id, clause count)]."""
    s = structure(chunks)
    out = []

    # 1. What it does
    if s["new_act"]:
        out.append(f"This bill makes a new law, {_act(s['new_act'])}.")
        if s["new_act"].startswith("Appropriation"):
            out.append("It allows the government to spend money.")
        if s["changed"]:
            out.append(f"It also changes {_plural(len(s['changed']), 'other law')}.")
    elif s["changed"]:
        n = len(s["changed"])
        if n == 1:
            out.append(f"This bill changes one law: {_act(s['changed'][0])}.")
        elif n <= 3:
            out.append(f"This bill changes {n} laws: {_list(s['changed'])}.")
        else:
            out.append(f"This bill changes {n} laws, including {_list(s['changed'][:2])}.")
    elif s["items"]:
        out.append("This bill changes other laws.")
    if s["repealed"]:
        out.append(
            f"It ends (repeals) {_list(s['repealed'][:3])}"
            + (f" and {len(s['repealed']) - 3} more." if len(s["repealed"]) > 3 else ".")
        )

    # 2. Size
    if s["new_act"]:
        out.append(f"It has {_plural(s['clauses'], 'clause')}.")
    elif s["items"]:
        out.append(
            f"It makes {_plural(s['items'], 'change')}, in {_plural(s['schedules'], 'schedule')}."
        )

    # 3. Who
    who = bill.get("who")
    if bill.get("type") == "Government" and who:
        out.append(f"A minister in the {e(who)} portfolio brought it.")
    elif who:
        out.append(f"{e(person(who))} brought it, as a private member's bill.")

    # 4. Where and when
    progress = bill.get("progress") or []
    if progress:
        first = progress[0]
        house = _HOUSES.get(first["chamber"], first["chamber"])
        out.append(f"It was introduced in {e(house)} on {e(_date(first['date']))}.")
    status = bill.get("status") or ""
    last = progress[-1]["date"] if progress else None
    if status in ("Act", "Assent"):
        out.append(f"It became law on {e(_date(last))}." if last else "It is now law.")
    elif status == "Passed Both Houses":
        out.append("Parliament passed it. It is waiting for royal assent.")
    elif status == "Not Proceeding":
        out.append("It is not going ahead.")
    elif status_plain:
        still = progress and status_plain.endswith(_HOUSES.get(progress[0]["chamber"], "?"))
        word = "still" if still else "now"
        out.append(f"It is {word} {e(status_plain[0].lower() + status_plain[1:])}.")

    # 5. Powers
    if powers:
        top = max(powers, key=lambda p: p[1])[0]
        name = e(plain_names.get(top, top))
        if len(powers) == 1:
            out.append(f"billwatch found clauses about 1 kind of power: {name}.")
        else:
            out.append(
                f"billwatch found clauses about {len(powers)} kinds of power, most about {name}."
            )
    else:
        out.append("billwatch's checks found no clauses about the powers it looks for.")

    # 6. Changes in Parliament
    if changed_link:
        out.append(f"<a href='{changed_link}'>It changed after it was introduced</a>.")
    return out


def key_facts(bill: dict, chunks: list[dict]) -> list[tuple[str, str]]:
    """The same facts as `sentences`, as (label, HTML value) pairs for a facts grid."""
    s = structure(chunks)
    facts = []
    if s["new_act"]:
        value = f"New law: <cite class='act-name'>{e(s['new_act'])}</cite>"
        if s["new_act"].startswith("Appropriation"):
            value += "<br><span class='fact-note'>Allows the government to spend money</span>"
        elif s["changed"]:
            value += f"<br><span class='fact-note'>Also changes {_plural(len(s['changed']), 'other law')}</span>"
        facts.append(("What it does", value))
    elif s["changed"]:
        names = ", ".join(f"<cite class='act-name'>{e(n)}</cite>" for n in s["changed"][:2])
        more = f" and {len(s['changed']) - 2} more" if len(s["changed"]) > 2 else ""
        value = f"Changes {_plural(len(s['changed']), 'law')}<br><span class='fact-note'>{names}{more}</span>"
        facts.append(("What it does", value))
    elif s["items"]:
        facts.append(("What it does", "Changes other laws"))
    if s["repealed"]:
        facts.append(("Ends (repeals)", _plural(len(s["repealed"]), "law")))
    if s["new_act"]:
        facts.append(("Size", _plural(s["clauses"], "clause")))
    elif s["items"]:
        facts.append(
            (
                "Size",
                f"{_plural(s['items'], 'change')}<br><span class='fact-note'>in {_plural(s['schedules'], 'schedule')}</span>",
            )
        )
    who = bill.get("who")
    if bill.get("type") == "Government" and who:
        facts.append(
            ("Brought by", f"A minister<br><span class='fact-note'>{e(who)} portfolio</span>")
        )
    elif who:
        facts.append(
            (
                "Brought by",
                f"{e(person(who))}<br><span class='fact-note'>Private member's bill</span>",
            )
        )
    progress = bill.get("progress") or []
    if progress:
        first = progress[0]
        house = {"House of Representatives": "House", "Senate": "Senate"}.get(
            first["chamber"], first["chamber"]
        )
        facts.append(
            (
                "Introduced",
                f"{e(_date(first['date']))}<br><span class='fact-note'>in the {e(house)}</span>",
            )
        )
    return facts
