"""Extract plain paragraphs from a .docx file without extra dependencies."""

from __future__ import annotations

import html
import io
import re
import zipfile

_PARA = re.compile(r"<w:p[ >].*?</w:p>", re.DOTALL)
# Text runs, plus the special elements Word uses in place of characters.
_TOKEN = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>|<w:(noBreakHyphen|softHyphen|tab|br)\s*/>")
_SPECIAL = {"noBreakHyphen": "-", "softHyphen": "", "tab": "\t", "br": "\n"}


def paragraphs(data: bytes) -> list[str]:
    """Return the non-empty paragraphs of a .docx document, in order."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
    out: list[str] = []
    for para in _PARA.findall(xml):
        parts = []
        for text, special in _TOKEN.findall(para):
            parts.append(_SPECIAL[special] if special else html.unescape(text))
        line = "".join(parts).replace(" ", " ").strip()
        if line:
            out.append(line)
    return out
