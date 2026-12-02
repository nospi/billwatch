import hashlib
import json
import xml.etree.ElementTree as ET

import pytest

from billwatch import analyse, diff, site
from billwatch.store import Store

EVIL = 'Evil <script>alert("x")</script> Bill 2026'


def _chunk(ref, heading, text):
    return {
        "ref": ref,
        "heading": heading,
        "location": "Part 1",
        "text": text,
        "sha256": hashlib.sha256(f"{heading}\n{text}".encode()).hexdigest(),
    }


def _store(tmp_path, monkeypatch):
    monkeypatch.setenv("BILLWATCH_HOME", str(tmp_path / "home"))
    store = Store(tmp_path / "home" / "billwatch.db")
    for bid, title in (("r1", "Example Bill 2026"), ("r2", EVIL)):
        store.upsert(
            {
                "id": bid,
                "title": title,
                "type": "Government",
                "who": "Home Affairs",
                "house": "House of Representatives",
                "status": "Before Reps",
                "summary": "A summary.",
                "url": f"https://www.aph.gov.au/x?bId={bid}",
                "updated": "2026-11-01T00:00:00+00:00",
                "first_seen": "2026-11-01T00:00:00+00:00",
                "activity": "2099-01-01",
                "progress": [
                    {
                        "chamber": "House of Representatives",
                        "event": "Introduced",
                        "date": "01 Nov 2026",
                    }
                ],
                "bill_doc": f"https://p/{bid}/first.docx",
                "em_doc": None,
                "seen": 0,
            }
        )
    first = [_chunk("cl 1", "Warrants", "A judge may issue a warrant.")]
    last = [_chunk("cl 1", "Warrants", "The Attorney-General may issue a warrant.")]
    for ord_, (label, chunks) in enumerate((("first-reps", first), ("aspassed", last))):
        store.add_version(
            {
                "bill_id": "r1",
                "kind": "bill",
                "label": label,
                "ord": ord_,
                "url": f"https://p/r1/{label}.docx",
                "sha256": "x",
                "fetched": "2026-11-01",
            },
            chunks,
        )
    store.add_version(
        {
            "bill_id": "r2",
            "kind": "bill",
            "label": "first-reps",
            "ord": 0,
            "url": "https://p/r2/first.docx",
            "sha256": "y",
            "fetched": "2026-11-01",
        },
        [
            _chunk(
                "cl 9",
                '<img src=x onerror="alert(1)">',
                "Not subject to civil or criminal liability.",
            )
        ],
    )
    rules = analyse.load_rules()
    for bid in ("r1", "r2"):
        vs = store.versions(bid, "bill")
        hits = analyse.flag(diff._clauses(store.chunks(vs[-1]["id"])), rules)
        store.upsert(
            {
                "id": bid,
                "title": store.get(bid)["title"],
                "first_seen": "x",
                "hits": analyse.as_dicts(hits),
                "score": analyse.score(hits, rules, None),
                "analysed": "2026-11-01",
            }
        )
    store.upsert_inquiry(
        {
            "key": "k1",
            "title": "Example Bill 2026",
            "url": "https://www.aph.gov.au/inq",
            "committee": "Legal Committee",
            "chamber": "Senate",
            "referred": "2026-11-01",
            "closes": "2099-01-01",
            "reports": "2099-02-01",
            "status": "Accepting Submissions",
            "bills": ["r1"],
            "current": 1,
            "first_seen": "x",
            "checked": "2026-11-01T00:00:00+00:00",
        }
    )
    return store, rules


def test_site_escapes_and_attributes(tmp_path, monkeypatch):
    store, rules = _store(tmp_path, monkeypatch)
    out = tmp_path / "site"
    result = site.build(store, rules, out, "https://example.test", search=False)
    assert result["bills"] == 2

    evil = (out / "bills" / "r2" / "index.html").read_text()
    assert "<script>alert" not in evil and "&lt;script&gt;" in evil
    assert "<img src=x" not in evil and "&lt;img" in evil
    # Only our own script files; no inline script anywhere (the CSP forbids it too).
    import re

    for page in out.rglob("*.html"):
        tags = re.findall(r"<script[^>]*>", page.read_text())
        assert all(
            re.fullmatch(r'<script src="[./]*(assets|pagefind)/[\w.-]+\.js"( defer)?>', t)
            for t in tags
        ), (page, tags)

    for page in ("index.html", "bills/r1/index.html", "deadlines/index.html", "about/index.html"):
        text = (out / page).read_text()
        assert "CC BY-NC-ND 4.0" in text and site.DISCLAIMER in text


def test_site_pages_feeds_and_api(tmp_path, monkeypatch):
    store, rules = _store(tmp_path, monkeypatch)
    out = tmp_path / "site"
    site.build(store, rules, out, "https://example.test", search=False)

    # Amended bill: a changes page with the flag gained.
    changes = (out / "bills" / "r1" / "changes" / "index.html").read_text()
    assert "Clauses added that billwatch checks for" in changes and "<ins>" in changes
    # Deadline shows on the home page and deadlines page.
    assert "Legal Committee" in (out / "deadlines" / "index.html").read_text()
    # Relative links from a nested page.
    assert 'href="../../assets/style.css"' in (out / "bills" / "r1" / "index.html").read_text()

    for feed in ("feeds/bills.xml", "feeds/deadlines.xml", "sitemap.xml"):
        ET.parse(out / feed)  # well-formed XML
    bills = json.loads((out / "api" / "bills.json").read_text())
    assert bills["count"] == 2 and "attribution" in bills
    one = json.loads((out / "api" / "bills" / "r1.json").read_text())
    assert "unread" not in one and one["inquiries"][0]["committee"] == "Legal Committee"
    amended = json.loads((out / "api" / "amended.json").read_text())
    assert amended["bills"][0]["flags_gained"][0]["rule"] == "non-judicial-warrant"
    assert (out / "_headers").read_text().count("Content-Security-Policy") == 1


def test_external_links_open_in_a_new_tab(tmp_path, monkeypatch):
    import re

    store, rules = _store(tmp_path, monkeypatch)
    out = tmp_path / "site"
    site.build(store, rules, out, "https://example.test", search=False)
    page = (out / "bills" / "r1" / "index.html").read_text()
    links = re.findall(r"<a [^>]*>", page)
    external = [a for a in links if re.search(r"href=['\"]https?://", a)]
    internal = [a for a in links if not re.search(r"href=['\"]https?://", a)]
    assert external and all("target='_blank'" in a and "noopener noreferrer" in a for a in external)
    assert not any("target=" in a for a in internal)
    assert page.count("(opens in a new tab)") == len(external)


def test_our_words_read_at_grade_7_or_lower(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
    import readability

    store, rules = _store(tmp_path, monkeypatch)
    out = tmp_path / "site"
    site.build(store, rules, out, "https://example.test", search=False)
    for page in (
        "index.html",
        "guide/index.html",
        "about/index.html",
        "deadlines/index.html",
        "bills/r1/index.html",
        "amended/index.html",
    ):
        result = readability.score(readability.our_text((out / page).read_text()))
        assert result["grade"] <= readability.TARGET, (page, result["grade"], result["long"])


def test_updates_feeds_full_clause_and_other_inquiries(tmp_path, monkeypatch):
    store, rules = _store(tmp_path, monkeypatch)
    store.upsert_inquiry(
        {
            "key": "k2",
            "title": "Inquiry into something else",
            "url": "https://www.aph.gov.au/other",
            "committee": "Topic Committee",
            "chamber": "Senate",
            "referred": "2026-11-01",
            "closes": "2099-03-01",
            "reports": None,
            "status": "Accepting Submissions",
            "bills": [],
            "current": 1,
            "first_seen": "x",
            "checked": "2026-11-01T00:00:00+00:00",
        }
    )
    out = tmp_path / "site"
    site.build(store, rules, out, "https://example.test", search=False)

    assert "Get updates" in (out / "updates" / "index.html").read_text()
    for rule in rules:
        ET.parse(out / "feeds" / "powers" / f"{rule.id}.xml")  # one valid feed per kind of power
    bill = (out / "bills" / "r1" / "index.html").read_text()
    assert "Show the full clause" in bill and "The Attorney-General may issue a warrant." in bill
    deadlines = (out / "deadlines" / "index.html").read_text()
    assert "Other open inquiries" in deadlines and "Inquiry into something else" in deadlines
    assert "New this fortnight" in (out / "index.html").read_text()


def test_analytics_off_by_default_and_on_when_given(tmp_path, monkeypatch):
    store, rules = _store(tmp_path, monkeypatch)
    out = tmp_path / "off"
    site.build(store, rules, out, "https://example.test", search=False)
    assert "cloudflareinsights" not in (out / "index.html").read_text()
    assert "cloudflareinsights" not in (out / "_headers").read_text()
    assert "Visits" not in (out / "about" / "index.html").read_text()

    out = tmp_path / "on"
    token = "0123456789abcdef0123456789abcdef"
    site.build(store, rules, out, "https://example.test", search=False, analytics=token)
    page = (out / "index.html").read_text()
    assert f'data-cf-beacon=\'{{"token": "{token}"}}\'' in page
    headers = (out / "_headers").read_text()
    assert "script-src 'self' https://static.cloudflareinsights.com 'wasm-unsafe-eval'" in headers
    assert "connect-src 'self' https://cloudflareinsights.com;" in headers
    assert "Visits" in (out / "about" / "index.html").read_text()

    out = tmp_path / "auto"
    site.build(store, rules, out, "https://example.test", search=False, analytics="auto")
    assert "cloudflareinsights" not in (out / "index.html").read_text()  # Cloudflare injects it
    assert "https://static.cloudflareinsights.com" in (out / "_headers").read_text()
    assert "Visits" in (out / "about" / "index.html").read_text()

    with pytest.raises(ValueError):
        site.build(store, rules, tmp_path / "bad", "https://x.test", search=False, analytics="a'b")
