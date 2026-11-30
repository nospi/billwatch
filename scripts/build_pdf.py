# /// script
# requires-python = ">=3.12"
# dependencies = ["markdown>=3.6", "weasyprint>=62"]
# ///
"""Render README.md to the billwatch user guide PDF.

    uv run scripts/build_pdf.py                       # dist/billwatch-user-guide.pdf
    uv run scripts/build_pdf.py --example r7454       # add an example report as an appendix

Change README.md, never the PDF. Styling follows the house PDF guide (A4, red accents,
navy table headers) without company branding: billwatch is a civic tool.
"""

from __future__ import annotations

import argparse
import html
import re
import subprocess
from datetime import date
from pathlib import Path

import markdown
from weasyprint import HTML

ROOT = Path(__file__).resolve().parent.parent

CSS = """
@page {
  size: A4; margin: 2.5cm 2cm 2.5cm 2cm;
  @top-right { content: "billwatch user guide"; font-size: 8pt; color: #999; }
  @top-left { content: "%(date)s"; font-size: 8pt; color: #999; }
  @bottom-center { content: counter(page) " / " counter(pages); font-size: 8pt; color: #999; }
}
@page :first { @top-left { content: none; } @top-right { content: none; } @bottom-center { content: none; } }
body { font-family: 'Helvetica Neue', Arial, sans-serif; font-size: 10.5pt; line-height: 1.6; color: #2c2c2c; }
.title-page { page-break-after: always; padding-top: 7cm; }
.title-page .bar { width: 80px; height: 4px; background: #c0392b; margin-bottom: 18px; }
.title-page h1 { font-size: 32pt; font-weight: 700; color: #1a1a1a; margin: 0 0 8px 0; border: none; }
.title-page .subtitle { font-size: 14pt; font-weight: 300; color: #555; margin-bottom: 30px; }
.title-page .meta { font-size: 10pt; color: #888; }
.toc { page-break-after: always; }
.toc h2 { border: none; }
.toc ol { padding-left: 1.2em; }
.toc a { color: #2c2c2c; text-decoration: none; }
h1 { font-size: 22pt; color: #1a1a1a; }
h2 { font-size: 16pt; color: #1a1a1a; border-bottom: 2px solid #c0392b; padding-bottom: 4px; margin-top: 28px; page-break-after: avoid; }
h3 { font-size: 12pt; color: #333; page-break-after: avoid; }
h4 { font-size: 10.5pt; color: #555; font-weight: 600; page-break-after: avoid; }
.section-break { page-break-before: always; }
p, li { orphans: 3; widows: 3; }
code { font-family: 'DejaVu Sans Mono', Menlo, monospace; font-size: 9pt; background: #f3f4f6; padding: 1px 4px; border-radius: 3px; }
pre { background: #f3f4f6; padding: 10px 12px; border-radius: 4px; font-size: 9pt; white-space: pre-wrap; page-break-inside: avoid; }
pre code { background: none; padding: 0; }
table { width: 100%%; border-collapse: collapse; font-size: 9.5pt; page-break-inside: avoid; margin: 10px 0; }
thead th { background: #2c3e50; color: #fff; padding: 8px 10px; font-size: 9pt; text-transform: uppercase; letter-spacing: 0.3pt; text-align: left; }
tbody td { padding: 7px 10px; border-bottom: 1px solid #e5e5e5; vertical-align: top; }
tbody tr:nth-child(even) { background: #f8f9fa; }
blockquote { background: #fef3cd; border-left: 4px solid #f0ad4e; margin: 14px 0; padding: 10px 14px; page-break-inside: avoid; }
blockquote p { margin: 0; }
.appendix blockquote { background: #f8f9fa; border-left: 3px solid #c0392b; font-size: 9pt; }
.appendix { font-size: 9.5pt; }
.closing { margin-top: 30px; font-size: 9pt; color: #888; font-style: italic; text-align: center; }
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--example", help="Bill id to add as an example report (needs local data).")
    ap.add_argument(
        "--per-rule", type=int, default=2, help="Clauses quoted per flag in the example."
    )
    ap.add_argument("--out", default=str(ROOT / "dist" / "billwatch-user-guide.pdf"))
    args = ap.parse_args()

    readme = (ROOT / "README.md").read_text()
    _title_md, _, body_md = readme.partition("\n")
    intro, _, rest = body_md.strip().partition("\n## ")
    rest = "## " + rest

    body = _md(rest)
    body = _anchor_h2(body)
    # Start the command reference on a new page.
    body = body.replace(
        '<h2 id="command-reference">', '<h2 class="section-break" id="command-reference">'
    )

    appendix = ""
    if args.example:
        report = subprocess.run(
            [
                "uv",
                "run",
                "billwatch",
                "show",
                args.example,
                "--markdown",
                "--per-rule",
                str(args.per_rule),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        report = re.sub(
            r"^(#+) ", lambda m: "#" * (len(m.group(1)) + 1) + " ", report, flags=re.MULTILINE
        )
        appendix = (
            '<div class="section-break appendix"><h2 id="example-report">Appendix: an example report</h2>'
            f"<p>This is the output of <code>billwatch show {args.example} --markdown</code> on "
            f"{date.today().day} {date.today():%B %Y}, with {args.per_rule} quoted clauses per flag. "
            "Run the command yourself for the current report.</p>" + _md(report) + "</div>"
        )

    toc_items = re.findall(r'<h2[^>]*id="([^"]+)"[^>]*>(.*?)</h2>', body + appendix)
    toc = "".join(f'<li><a href="#{i}">{t}</a></li>' for i, t in toc_items)
    today = date.today()

    doc = f"""<!DOCTYPE html><html lang="en-AU"><head><meta charset="UTF-8">
<title>billwatch user guide</title><style>{CSS % {"date": f"{today.day} {today:%B %Y}"}}</style></head><body>
<div class="title-page"><div class="bar"></div>
<h1>billwatch</h1>
<div class="subtitle">Watch the bills in the Parliament of Australia. User guide.</div>
<div class="meta">{today.day} {today:%B %Y}</div></div>
<div class="toc"><h2>Contents</h2>{_md(intro.strip())}<ol>{toc}</ol></div>
{body}{appendix}
<p class="closing">billwatch flags are reasons to read a clause. They are not legal conclusions.</p>
</body></html>"""

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    (out.with_suffix(".html")).write_text(doc)
    HTML(string=doc, base_url=str(ROOT)).write_pdf(out)
    print(out)


def _md(text: str) -> str:
    return markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])


def _anchor_h2(body: str) -> str:
    def slug(m: re.Match) -> str:
        text = m.group(1)
        sid = re.sub(r"[^a-z0-9]+", "-", html.unescape(re.sub(r"<[^>]+>", "", text)).lower()).strip(
            "-"
        )
        return f'<h2 id="{sid}">{text}</h2>'

    return re.sub(r"<h2>(.*?)</h2>", slug, body)


if __name__ == "__main__":
    main()
