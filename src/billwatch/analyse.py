"""Local, deterministic analysis: rule flags with clause citations, and the rights
the government itself says a bill engages (from the explanatory memorandum).

Nothing here draws a conclusion. Every output points at text a person must read.
"""

from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from importlib import resources
from pathlib import Path

import yaml

from .clauses import Clause

SNIPPET = 110  # characters of context on each side of a match


@dataclass
class Rule:
    id: str
    label: str
    weight: int
    why: str
    patterns: list[re.Pattern]
    plain: str = ""  # "N clauses about <plain>" on the public site


@dataclass
class Hit:
    rule: str
    ref: str
    heading: str
    location: str
    snippet: str


@dataclass
class Right:
    name: str
    mentions: int
    limited: bool  # a sentence that names the right also says "limit"


def load_rules(home: Path | None = None) -> list[Rule]:
    """Rules from $BILLWATCH_HOME/rules.yaml if it exists, else the packaged default."""
    override = (home or _home()) / "rules.yaml"
    if override.exists():
        raw = override.read_text()
    else:
        raw = resources.files("billwatch").joinpath("rules.yaml").read_text()
    return [
        Rule(
            id=r["id"],
            label=r["label"],
            weight=int(r.get("weight", 1)),
            why=r.get("why", ""),
            plain=r.get("plain", ""),
            patterns=[re.compile(p, re.IGNORECASE) for p in r["patterns"]],
        )
        for r in yaml.safe_load(raw)["rules"]
    ]


def flag(clauses: list[Clause], rules: list[Rule]) -> list[Hit]:
    """One hit per (rule, clause) pair that matches."""
    hits: list[Hit] = []
    for clause in clauses:
        text = _norm(f"{clause.heading}. {clause.text}")
        for rule in rules:
            for pattern in rule.patterns:
                if m := pattern.search(text):
                    hits.append(
                        Hit(rule.id, clause.ref, clause.heading, clause.location, _snip(text, m))
                    )
                    break
    return hits


# Canonical rights, and the phrases a Statement of Compatibility uses for them.
_RIGHTS: dict[str, str] = {
    "Privacy": r"right to privacy|article 17\b",
    "Fair trial / fair hearing": r"fair trial|fair hearing|article 14\(1\)",
    "Freedom from self-incrimination": r"14\(3\)\(g\)|self-incrimination",
    "Presumption of innocence": r"presumption of innocence|article 14\(2\)",
    "Liberty / freedom from arbitrary detention": r"right to liberty|arbitrary (arrest|detention)",
    "Freedom of movement": r"freedom of movement|article 12\b",
    "Freedom of expression": r"freedom of expression|article 19\b",
    "Freedom of association": r"freedom of association|article 22\b",
    "Peaceful assembly": r"peaceful assembly|article 21\b",
    "Equality / non-discrimination": r"non-discrimination|right to equality|article 26\b",
    "Effective remedy": r"effective remedy|article 2\(3\)",
    "Double jeopardy": r"double jeopardy|article 14\(7\)",
    "Rights of the child": r"rights of the child|best interests? of the child",
    "Social security": r"right to social security",
    "Work": r"right to work\b",
    "Health": r"right to health",
    "Torture / cruel treatment": r"torture|cruel, inhuman",
    "Non-refoulement": r"non-refoulement",
}
_SOC = re.compile(r"statement of compatibility with human rights", re.IGNORECASE)
_NONE = re.compile(r"does not engage any of the applicable rights", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.;])\s+")


def rights(em_paragraphs: list[str]) -> list[Right] | None:
    """Rights named in the EM's Statement of Compatibility.

    Returns None when there is no statement, and [] when it says no rights are engaged.
    """
    starts = [i for i, p in enumerate(em_paragraphs) if _SOC.search(p) and len(p) < 120]
    if not starts:
        return None
    # The full statement is usually the last heading with that title (often Attachment A).
    text = _norm(" ".join(em_paragraphs[starts[-1] :]))
    if _NONE.search(text):
        return []
    sentences = _SENTENCE.split(text)
    found: list[Right] = []
    for name, pattern in _RIGHTS.items():
        rx = re.compile(pattern, re.IGNORECASE)
        hit = [s for s in sentences if rx.search(s)]
        if hit:
            found.append(
                Right(name, len(hit), any(re.search(r"\blimit", s, re.IGNORECASE) for s in hit))
            )
    return found


def score(hits: list[Hit], rules: list[Rule], rights_: list[Right] | None) -> int:
    """Sum of weights of distinct matching rules, plus 1 per right the EM says is limited."""
    weights = {r.id: r.weight for r in rules}
    total = sum(weights.get(rid, 0) for rid in {h.rule for h in hits})
    return total + sum(1 for r in rights_ or [] if r.limited)


def as_dicts(items) -> list[dict]:
    return [asdict(i) for i in items]


def _home() -> Path:
    return Path(os.environ.get("BILLWATCH_HOME", Path.home() / ".local/share/billwatch"))


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _snip(text: str, m: re.Match) -> str:
    a, b = max(0, m.start() - SNIPPET), min(len(text), m.end() + SNIPPET)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")
