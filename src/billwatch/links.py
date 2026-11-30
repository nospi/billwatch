"""Link committee inquiries to bills by their titles.

Bill inquiries usually use the bill title ("Universities Accord ... Bill 2026"). Some
reviews use only the core name ("Review of the Australian Criminal Intelligence
Commission Reform Package 2026"), so the core name (title without "Bill 2026" or
"[No. 2]") also counts, if it is specific enough.
"""

from __future__ import annotations

import re

_TAIL = re.compile(r"\s+Bill\s+\d{4}(\s*\[No\.\s*\d+\])?\s*$", re.IGNORECASE)


def fold(text: str) -> str:
    """Lower case with straight quotes and single spaces (APH uses both quote kinds)."""
    text = text.lower().replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", text).strip()


def core_name(title: str) -> str | None:
    """The specific part of a bill title, or None if it is too generic to match on.

    "Australian Criminal Intelligence Commission Bill 2026" -> "australian criminal
    intelligence commission". A bare "... Amendment" stem (for example "Commonwealth
    Electoral Amendment") is shared by many bills, so it does not count.
    """
    core = fold(_TAIL.sub("", title))
    generic = core.endswith("amendment") and "(" not in core
    if core == fold(title) or len(core.split()) < 3 or generic:
        return None
    return core


def match_bills(inquiry_title: str, titles: dict[str, str]) -> list[str]:
    """Bill ids whose full title or specific core name is in the inquiry title."""
    low = fold(inquiry_title)
    found = []
    for bid, title in titles.items():
        core = core_name(title)
        if fold(title) in low or (core and re.search(rf"\b{re.escape(core)}\b", low)):
            found.append(bid)
    return found
