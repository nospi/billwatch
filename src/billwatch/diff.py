"""Compare two versions of a bill clause by clause, and show which flags changed."""

from __future__ import annotations

import difflib
from dataclasses import dataclass, field

from . import analyse
from .clauses import Clause


@dataclass
class Change:
    ref: str
    heading: str
    kind: str  # "added", "removed" or "changed"
    old: str = ""
    new: str = ""


@dataclass
class Comparison:
    changes: list[Change] = field(default_factory=list)
    gained: list[analyse.Hit] = field(default_factory=list)  # flags only in the new version
    lost: list[analyse.Hit] = field(default_factory=list)  # flags only in the old version

    def counts(self) -> dict[str, int]:
        out = {"added": 0, "removed": 0, "changed": 0}
        for c in self.changes:
            out[c.kind] += 1
        return out


def compare(old: list[dict], new: list[dict], rules: list[analyse.Rule]) -> Comparison:
    """Compare two lists of stored chunks (dicts with ref, heading, location, text, sha256)."""
    old_by = {c["ref"]: c for c in old}
    new_by = {c["ref"]: c for c in new}
    result = Comparison()
    for c in new:
        before = old_by.get(c["ref"])
        if before is None:
            result.changes.append(Change(c["ref"], c["heading"], "added", new=c["text"]))
        elif before["sha256"] != c["sha256"]:
            result.changes.append(
                Change(c["ref"], c["heading"], "changed", before["text"], c["text"])
            )
    for c in old:
        if c["ref"] not in new_by:
            result.changes.append(Change(c["ref"], c["heading"], "removed", old=c["text"]))

    old_hits = {(h.rule, h.ref): h for h in analyse.flag(_clauses(old), rules)}
    new_hits = {(h.rule, h.ref): h for h in analyse.flag(_clauses(new), rules)}
    result.gained = [h for k, h in new_hits.items() if k not in old_hits]
    result.lost = [h for k, h in old_hits.items() if k not in new_hits]
    return result


def words(old: str, new: str, context: int = 8) -> list[tuple[str, str]]:
    """Word-level diff as (tag, text) pairs; tag is "same", "del" or "ins".

    Long unchanged runs are cut to `context` words on each side.
    """
    a, b = old.split(), new.split()
    out: list[tuple[str, str]] = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            run = a[i1:i2]
            if len(run) > 2 * context:
                run = [*run[:context], "…", *run[-context:]]
            out.append(("same", " ".join(run)))
            continue
        if i2 > i1:
            out.append(("del", " ".join(a[i1:i2])))
        if j2 > j1:
            out.append(("ins", " ".join(b[j1:j2])))
    return out


def _clauses(chunks: list[dict]) -> list[Clause]:
    return [Clause(c["ref"], c["heading"], c["location"], [c["text"]]) for c in chunks]
