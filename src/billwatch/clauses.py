"""Split bill text into clauses (or schedule items) so every flag has a citation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# "126  Self-incrimination etc." or "126\tSelf-incrimination etc."
# Table-of-contents lines end with a tab and a page number, so they do not match.
_HEADING = re.compile(r"^(\d+[A-Z]*)[\t ]+([A-Z(][^\t]{1,200}?)$")
_TOC_TAIL = re.compile(r"\t\d+$")
_STRUCT = re.compile(r"^(Chapter|Part|Division|Subdivision)\s+([0-9A-Z]+)\s*[—–-]\s*(.+)$")
_SCHEDULE = re.compile(r"^Schedule\s+(\d+[A-Z]*)\s*[—–-]\s*(.+)$")
# An Act title on its own line inside a schedule, e.g. "Crimes Act 1914".
_ACT = re.compile(r"^[A-Z][A-Za-z ,'()&-]+ Act \d{4}$")


@dataclass
class Clause:
    ref: str  # "cl 126" or "Sch 1 item 12"
    heading: str
    location: str  # "Part 3, Division 6" or "Sch 1, Crimes Act 1914"
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(self.lines)


def split(paragraphs: list[str]) -> list[Clause]:
    """Return the clauses of a bill. Front matter and the contents table are skipped."""
    start = _body_start(paragraphs)
    if start is None:
        return [Clause("whole", "Whole document", "", list(paragraphs))]

    clauses: list[Clause] = []
    struct: dict[str, str] = {}
    schedule: str | None = None
    act: str | None = None
    current: Clause | None = None

    for line in paragraphs[start:]:
        if _TOC_TAIL.search(line):
            continue
        if m := _SCHEDULE.match(line):
            schedule, act, struct = m.group(1), None, {}
            continue
        if m := _STRUCT.match(line):
            level = m.group(1)
            struct[level] = f"{level} {m.group(2)}"
            # A new Part resets the Division below it, and so on.
            order = ["Chapter", "Part", "Division", "Subdivision"]
            for lower in order[order.index(level) + 1 :]:
                struct.pop(lower, None)
            continue
        if schedule and _ACT.match(line):
            act = line
            continue
        if m := _HEADING.match(line):
            num, heading = m.group(1), m.group(2).strip()
            if schedule and current is not None and not _next_item(num, heading, current.ref):
                # A section heading inserted by the current item, e.g. "4AB  Definition of ...".
                current.heading += f" (new s {num} {heading})"
                current.lines.append(line)
                continue
            if schedule:
                ref = f"Sch {schedule} item {num}"
                location = ", ".join(x for x in (f"Sch {schedule}", act) if x)
            else:
                ref = f"cl {num}"
                location = ", ".join(
                    struct[k] for k in ("Chapter", "Part", "Division") if k in struct
                )
            current = Clause(ref, heading, location)
            clauses.append(current)
            continue
        if current is not None:
            current.lines.append(line)

    return clauses or [Clause("whole", "Whole document", "", list(paragraphs))]


# How the heading of an amending item starts: it names the place it amends.
_ITEM_HEADING = re.compile(
    r"^(Sub)?(sections?|paragraphs?|subparagraphs?|clauses?|subclauses?|items?|divisions?|"
    r"subdivisions?|parts?|chapters?|schedules?|after|before|at the end|in the appropriate|"
    r"the whole|application|transitional|saving|definitions?|notes?|tables?|repeal|amendments?|"
    r"heading|title|preamble|section heading)\b",
    re.IGNORECASE,
)


def _next_item(num: str, heading: str, previous_ref: str) -> bool:
    """True if a heading inside a schedule starts a new amending item.

    Items are plain numbers that go up, but can skip numbers (an item removed by
    amendment keeps its gap). A section inserted by an item ("33  Making
    declaration ...") also has a number, so a jump is accepted only when the
    heading reads like an item heading.
    """
    if not num.isdigit():
        return False
    if num == "1" or " item " not in previous_ref:
        return True
    n, prev = int(num), int(previous_ref.rsplit(" ", 1)[1])
    if n == prev + 1:
        return True
    return prev < n <= prev + 20 and bool(_ITEM_HEADING.match(heading))


def _body_start(paragraphs: list[str]) -> int | None:
    """Index of the first real clause heading ("1  Short title" in most bills)."""
    for i, line in enumerate(paragraphs):
        m = _HEADING.match(line)
        if m and m.group(1) == "1" and not _TOC_TAIL.search(line):
            return i
    return None


# A short line with no full stop at the end is probably a heading in an EM.
_EM_HEADING = re.compile(r"^[A-Z][^.]{2,100}$")


def em_chunks(paragraphs: list[str], words: int = 250) -> list[Clause]:
    """Group EM paragraphs into chunks of about `words` words, cut at headings.

    The ref is the number of the first paragraph ("EM para 40"), so a reader can find it.
    """
    chunks: list[Clause] = []
    heading = ""
    current: Clause | None = None
    count = 0
    for i, para in enumerate(paragraphs, start=1):
        is_heading = bool(_EM_HEADING.match(para)) and len(para.split()) <= 14
        if is_heading:
            heading = para
        if current is None or is_heading or count >= words:
            current = Clause(f"EM para {i}", heading, "", [])
            chunks.append(current)
            count = 0
        current.lines.append(para)
        count += len(para.split())
    return chunks


# Headings that say nothing about what a bill does.
_GENERIC = re.compile(
    r"(?i)^(preliminary|miscellaneous|general|definitions|interpretation|amendments?|"
    r"main amendments|other amendments|consequential amendments|consequential and transitional .*|"
    r"(application|transitional|saving)\b.*|"
    r"repeals?|.*amendments of other acts)$"
)


def headings(paragraphs: list[str]) -> list[dict]:
    """The Chapter, Part and Schedule headings of a bill, in order, without the contents table.

    Drafters write these titles to describe each part, so together they show what a bill
    does in its own words. `generic` marks titles like "Preliminary" or "Amendments".
    """
    start = _body_start(paragraphs) or 0
    out: list[dict] = []
    seen: set[tuple] = set()
    in_schedule = False
    for line in paragraphs[start:]:
        if _TOC_TAIL.search(line):
            continue
        m = _SCHEDULE.match(line)
        kind, num, title = ("Schedule", m.group(1), m.group(2)) if m else (None, None, None)
        if not m and (m := _STRUCT.match(line)) and m.group(1) in ("Chapter", "Part"):
            kind, num, title = m.group(1), m.group(2), m.group(3)
        if not kind:
            continue
        in_schedule = in_schedule or kind == "Schedule"
        # Inside a schedule, a Part like "Part VIA" or "Part 4A" is being inserted into
        # another Act; the bill's own Parts there are numbered 1, 2, 3.
        if in_schedule and kind == "Part" and not num.isdigit():
            continue
        title = title.strip()
        key = (kind, num, title)
        if key in seen:
            continue
        seen.add(key)
        out.append(
            {"kind": kind, "num": num, "title": title, "generic": bool(_GENERIC.match(title))}
        )
    return out
