"""Reading grade of billwatch's own words on the built site.

    uv run python scripts/readability.py [site]      # default folder: site/

APH text (bill titles, summaries, quoted clauses, changed clauses, progress
records) is removed first: we must quote it unchanged, so it is not ours to fix.
The score is the Flesch-Kincaid grade level. Target: grade 7 or lower (Year 7 reading age): stricter than the usual
Year 7-8 guidance for public content.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import textstat
from bs4 import BeautifulSoup

TARGET = 7.0
LONG_SENTENCE = 20  # words

# Elements that hold APH text, official names and terms (shown after the plain words,
# for people who cite them), or are not prose (navigation, forms, data).
NOT_OURS = [
    "script",
    "style",
    "form",
    "nav",
    "table",
    "blockquote",
    "del",
    "ins",
    "a.title",
    ".official",
    ".diff",
    ".flag-ref",
    ".kicker",
    ".cite",
    ".sources",
    "article h1",
    ".date",
    ".visually-hidden",
    ".ext",
    "code",
    ".change h3",
    ".committee",
    ".term",
    ".clause",
    "cite",
    ".official-list",
]

PAGES = [
    "",
    "guide/",
    "about/",
    "deadlines/",
    "amended/",
    "flags/",
    "bills/",
    "search/",
    "updates/",
]


def our_text(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for selector in NOT_OURS:
        for el in soup.select(selector):
            el.decompose()
    main = soup.find("main") or soup
    footer = soup.find("footer")
    tags = ["h1", "h2", "h3", "p", "li", "dt", "dd", "summary"]
    # Leaf blocks only: a list item that holds paragraphs would count its text twice.
    blocks = [el.get_text(" ", strip=True) for el in main.find_all(tags) if not el.find(tags)]
    if footer:
        blocks += [p.get_text(" ", strip=True) for p in footer.find_all("p")]
    # Each block is its own sentence group; end it so headings and labels do not merge.
    text = " ".join(b if re.search(r"[.?!:]$", b) else b + "." for b in blocks if b)
    return re.sub(r"\s+", " ", text)


def score(text: str) -> dict:
    sentences = [s for s in re.split(r"(?<=[.?!])\s+", text) if len(s.split()) > 1]
    long = [s for s in sentences if len(s.split()) > LONG_SENTENCE]
    return {
        "grade": textstat.flesch_kincaid_grade(text),
        "ease": textstat.flesch_reading_ease(text),
        "words": len(text.split()),
        "avg_sentence": round(len(text.split()) / max(len(sentences), 1), 1),
        "long": long,
    }


def pages(site: Path) -> list[tuple[str, Path]]:
    out = [(p or "home", site / p / "index.html") for p in PAGES]
    bills = sorted((site / "bills").glob("*/index.html"))
    # Two bill pages: one with many kinds of power, one with an open inquiry if possible.
    out += [(f"bill {b.parent.name}", b) for b in bills[:: max(len(bills) // 4, 1)][:4]]
    return [(n, p) for n, p in out if p.exists()]


def main() -> int:
    site = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
    worst = 0.0
    for name, path in pages(site):
        s = score(our_text(path.read_text()))
        worst = max(worst, s["grade"])
        flag = "" if s["grade"] <= TARGET else "  <-- above target"
        print(
            f"{name:22} grade {s['grade']:5.1f}  ease {s['ease']:5.1f}  "
            f"avg sentence {s['avg_sentence']:4} words{flag}"
        )
        for sentence in s["long"]:
            print(f"    long ({len(sentence.split())} words): {sentence[:140]}")
    print(f"\nHighest grade: {worst:.1f} (target {TARGET})")
    return 0 if worst <= TARGET else 1


if __name__ == "__main__":
    raise SystemExit(main())
