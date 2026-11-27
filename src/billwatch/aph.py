"""Read bills from the Parliament of Australia (APH) website.

Sources:
- ParlInfo "billhome" RSS feed: every bill, newest update first (about 500 items).
- APH bill page: type, sponsor or portfolio, status, summary, progress, documents.
- ParlInfo downloads: bill text and explanatory memorandum (.docx).

The APH firewall rejects non-browser user agents. We send a browser user agent
with a "billwatch" suffix so the tool still shows in their logs, wait between
requests, and cache every download.
"""

from __future__ import annotations

import hashlib
import html
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import unquote

import httpx

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36 billwatch/0.1"
)
FEED_URL = (
    "https://parlinfo.aph.gov.au/parlInfo/feeds/rss.w3p;adv=yes;orderBy=date-eFirst;"
    "page={page};query=Dataset%3Abillhome;resCount=500"
)
PAGE_URL = "https://www.aph.gov.au/Parliamentary_Business/Bills_Legislation/Bills_Search_Results/Result?bId={id}"
INQUIRIES_URL = "https://www.aph.gov.au/Parliamentary_Business/Committees/Current_Inquiries"
INQUIRY_URL = "https://www.aph.gov.au/search/url/Inquiry/{key}"
DELAY = 1.0  # seconds between requests to APH

_ID = re.compile(r"billhome(?:%2F|/)([rs]\d+)")
_DATE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}$")
_CHAMBERS = {"House of Representatives", "Senate"}


@dataclass
class FeedItem:
    id: str
    title: str
    updated: datetime


@dataclass
class Stage:
    chamber: str
    event: str
    date: str  # as printed by APH, e.g. "25 Mar 2026"


@dataclass
class Version:
    kind: str  # "bill" or "em"
    label: str  # "first-reps", "third-reps", "aspassed", or the EM file name
    url: str


# Order of bill text versions, oldest first.
_BILL_ORDER = ("first-", "third-", "aspassed")


@dataclass
class BillPage:
    id: str
    title: str
    url: str
    fields: dict[str, str]
    summary: str
    progress: list[Stage] = field(default_factory=list)
    bill_doc: str | None = None  # URL of the latest bill text (.docx)
    em_doc: str | None = None  # URL of the explanatory memorandum (.docx)
    versions: list[Version] = field(default_factory=list)  # every document, oldest bill text first


@dataclass
class Inquiry:
    key: str  # APH inquiry key, e.g. "27521_27_"
    title: str
    url: str
    committee: str
    chamber: str  # "Senate", "House" or "Joint"
    referred: str | None  # ISO dates
    closes: str | None  # submissions close
    reports: str | None  # reporting date
    status: str  # e.g. "Accepting Submissions", "Submissions Closed"
    bills: list[str] = field(default_factory=list)  # bill ids linked from the page


class Client:
    def __init__(self, cache: Path, delay: float = DELAY):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.delay = delay
        self._last = 0.0
        self._http = httpx.Client(
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xml,*/*"},
            timeout=60,
            follow_redirects=True,
        )

    def get(self, url: str, retries: int = 3) -> bytes:
        """GET with the polite delay. Retries timeouts and 5xx errors with a growing wait."""
        for attempt in range(retries + 1):
            wait = self._last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                resp = self._http.get(url.replace(" ", "%20"))
                self._last = time.monotonic()
                if resp.status_code < 500:
                    break
                error: Exception = httpx.HTTPStatusError(
                    f"{resp.status_code} from APH", request=resp.request, response=resp
                )
            except httpx.TransportError as exc:  # timeouts, connection resets
                self._last = time.monotonic()
                error = exc
            if attempt == retries:
                raise error
            time.sleep(5 * 2**attempt)
        resp.raise_for_status()
        self.last_url = str(resp.url)
        if b"WAF Block" in resp.content[:2000]:
            raise RuntimeError(f"APH firewall blocked the request: {url}")
        return resp.content

    def download(self, url: str) -> bytes:
        """Fetch a document once; later calls read the local cache."""
        path = self.cache / hashlib.sha1(url.encode()).hexdigest()
        if path.exists():
            return path.read_bytes()
        data = self.get(url)
        path.write_bytes(data)
        return data

    def feed(self, page: int = 0) -> list[FeedItem]:
        """One page of the feed (500 bills). Page 0 is the newest; higher pages go back in time."""
        return parse_feed(self.get(FEED_URL.format(page=page)))

    def inquiries(self) -> list[tuple[str, str]]:
        """(key, title) of every current committee inquiry."""
        return parse_inquiry_list(self.get(INQUIRIES_URL).decode("utf-8", errors="ignore"))

    def inquiry(self, key: str) -> Inquiry:
        page = self.get(INQUIRY_URL.format(key=key)).decode("utf-8", errors="ignore")
        return parse_inquiry(key, self.last_url, page)

    def page(self, bill_id: str) -> BillPage:
        url = PAGE_URL.format(id=bill_id)
        return parse_page(bill_id, url, self.get(url).decode("utf-8", errors="ignore"))


def parse_feed(xml: bytes) -> list[FeedItem]:
    items = []
    for it in ET.fromstring(xml).iter("item"):
        m = _ID.search(it.findtext("link") or "")
        if not m:
            continue
        items.append(
            FeedItem(
                id=m.group(1),
                title=(it.findtext("title") or "").strip(),
                updated=parsedate_to_datetime(it.findtext("pubDate")),
            )
        )
    return items


def parse_page(bill_id: str, url: str, page: str) -> BillPage:
    fields = {
        _text(dt): _text(dd)
        for dt, dd in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>", page, re.DOTALL)
    }
    lines = _lines(page)
    titles = [t for h in re.findall(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL) if (t := _text(h))]
    title = titles[0] if titles else ""

    summary = " ".join(_between(lines, "Summary", "Progress"))
    progress: list[Stage] = []
    chamber, pending = "", []
    for line in _between(lines, "Progress", "Documents and transcripts"):
        if line in _CHAMBERS:
            chamber, pending = line, []
        elif _DATE.match(line) and pending:
            # Assent spans several lines: "Assent", "Act no", ":", "83", "Year", ":", "2026".
            event = " ".join(pending).replace(" : ", ": ").replace(" :", ":")
            progress.append(Stage(chamber, event, line))
            pending = []
        else:
            pending.append(line)

    links = [html.unescape(h) for h in re.findall(r'href="([^"]+)"', page)]
    return BillPage(
        id=bill_id,
        title=title,
        url=url,
        fields=fields,
        summary=summary,
        progress=progress,
        bill_doc=_pick_bill(bill_id, links),
        em_doc=_pick_em(bill_id, links),
        versions=_versions(bill_id, links),
    )


def _versions(bill_id: str, links: list[str]) -> list[Version]:
    """Every bill text and EM on the page, without duplicates. Bill text oldest first."""
    seen: set[str] = set()
    bills, ems = [], []
    for u in links:
        if u in seen:
            continue
        if m := re.search(rf"/bills/{bill_id}_([^/]+)/toc_word/", u):
            seen.add(u)
            bills.append(Version("bill", m.group(1), u))
        elif m := re.search(rf"/ems/{bill_id}_ems_[^/]+/upload_word/([^;]+)", u):
            seen.add(u)
            name = re.sub(r"\.docx$", "", unquote(m.group(1)), flags=re.IGNORECASE)
            ems.append(Version("em", name, u))
    bills.sort(key=lambda v: _bill_rank(v.label))
    return bills + ems


def _bill_rank(label: str) -> int:
    for i, prefix in enumerate(_BILL_ORDER):
        if label.startswith(prefix):
            return i
    return len(_BILL_ORDER)


def _pick_bill(bill_id: str, links: list[str]) -> str | None:
    """Latest version of the bill text: as passed, then third reading, then first."""
    docs = [u for u in links if f"/bills/{bill_id}_" in u and "/toc_word/" in u]
    for version in ("_aspassed/", "_third-", "_first-"):
        for u in docs:
            if version in u:
                return u
    return docs[0] if docs else None


def _pick_em(bill_id: str, links: list[str]) -> str | None:
    """The main explanatory memorandum: revised if there is one, not a supplementary."""
    docs = [u for u in links if f"/ems/{bill_id}_ems_" in u and "/upload_word/" in u]
    for u in docs:
        if "revised" in u.lower():
            return u
    for u in docs:
        if "supp" not in u.lower():
            return u
    return docs[0] if docs else None


def _lines(page: str) -> list[str]:
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.DOTALL)
    text = html.unescape(re.sub(r"<[^>]+>", "\n", body))
    return [ln.strip() for ln in text.split("\n") if ln.strip()]


def _between(lines: list[str], start: str, end: str) -> list[str]:
    try:
        a = lines.index(start) + 1
    except ValueError:
        return []
    b = lines.index(end, a) if end in lines[a:] else len(lines)
    return lines[a:b]


def _text(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", fragment))).strip()


_INQ_LINK = re.compile(r"<a href='/search/url/Inquiry/([^']+)'>([^<]+)</a>")
_MONTHS = "January February March April May June July August September October November December"
_LONG_DATE = re.compile(rf"\b(\d{{1,2}}) ({'|'.join(_MONTHS.split())}) (\d{{4}})\b")
_STATUS = re.compile(
    r"^(accepting submissions|submissions closed|inquiry referred|report tabled|current|"
    r"completed|inquiry completed|public hearings?.*|hearings? scheduled.*)$",
    re.IGNORECASE,
)
_LABELS = {
    "Committee:": "committee",
    "Date referred:": "referred",
    "Submissions close:": "closes",
    "Reporting date:": "reports",
}


def parse_inquiry_list(page: str) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for key, title in _INQ_LINK.findall(page):
        seen.setdefault(key, _text(title))
    return list(seen.items())


def parse_inquiry(key: str, url: str, page: str) -> Inquiry:
    lines = _lines(page)
    found: dict[str, str] = {}
    status = ""
    for i, line in enumerate(lines[:-1]):
        if line in _LABELS and _LABELS[line] not in found:
            found[_LABELS[line]] = lines[i + 1]
        elif line.lower() == "inquiry status" and not status and _STATUS.match(lines[i + 1]):
            status = lines[i + 1]

    # Joint and House pages have no date fields; read the dates from sentences.
    if "closes" not in found or "reports" not in found:
        for line in lines:
            low = line.lower()
            if not _LONG_DATE.search(line) or len(line) > 400:
                continue
            if "submission" in low and "closes" not in found:
                found["closes"] = line
            elif (
                "report" in low
                and ("present" in low or "report by" in low)
                and "reports" not in found
            ):
                found["reports"] = line

    m = re.search(r"/Committees/(Senate|House|Joint)/([^/]+)/", url)
    chamber = m.group(1) if m else ""
    committee = found.get("committee") or ""
    if not committee and chamber == "Joint":
        committee = m.group(2).replace("_", " ")  # Joint URLs name the committee
    elif not committee and chamber == "House":
        committee = "House committee"  # House URLs name the inquiry, not the committee
    titles = [t for h in re.findall(r"<h1[^>]*>(.*?)</h1>", page, re.DOTALL) if (t := _text(h))]
    # Only bill links inside the inquiry details; sidebars link to other inquiries' bills.
    body = page[max(page.find("<body"), 0) :]
    start = max(body.find("Date referred"), body.find("Committee:"))
    end = body.find("Secretariat", start) if start >= 0 else -1
    details = body[start:end] if start >= 0 and end > start else body
    # Count a bill link only if it has visible text (APH pages contain empty stray links).
    links = re.findall(r"<a\s[^>]*bId=([rs]\d+)[^>]*>(.*?)</a>", details, re.DOTALL)
    bills = list(dict.fromkeys(bid for bid, text in links if _text(text)))
    closes = iso_date(found.get("closes"))
    if not status and closes and closes >= datetime.now().date().isoformat():
        status = "Accepting Submissions (inferred)"
    return Inquiry(
        key=key,
        title=titles[0] if titles else "",
        url=url,
        committee=committee,
        chamber=chamber,
        referred=iso_date(found.get("referred")),
        closes=closes,
        reports=iso_date(found.get("reports")),
        status=status,
        bills=bills,
    )


def iso_date(text: str | None) -> str | None:
    """First long date in the text, as ISO: "15 January 2027" -> "2027-01-15"."""
    if not text or not (m := _LONG_DATE.search(text)):
        return None
    return datetime.strptime(" ".join(m.groups()), "%d %B %Y").date().isoformat()
