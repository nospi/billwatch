# billwatch

On-demand CLI that watches Commonwealth bills (APH), flags coercive powers with clause citations, and lists the rights the EM says a bill limits. Read `README.md` first.

**If you are helping a person USE billwatch (briefings, deadlines, bill reports), follow `AGENTS.md`.** The rest of this file is for changing the code.

## Doctrine

- **Cite, never conclude.** Every flag points at a clause and quotes it. The tool never writes "this bill is bad" or a legal opinion. A lawyer or reader draws the conclusion. Keep the disclaimer in `show` output.
- **Local and deterministic.** No LLM in the analysis path. If one is added later, it must be optional, must quote clause references from the rule hits, and must never replace them.
- **Be polite to APH.** One request per second (`aph.DELAY`), cache every document, read only new bills and the pages of bills still before Parliament, and read each open inquiry page at most once every 20 hours. Do not remove the `billwatch` suffix from the user agent.

## Layout

- `src/billwatch/aph.py`: feed, bill page parser, document picker, download cache.
- `src/billwatch/docx.py`: `.docx` to paragraphs (handles non-breaking hyphens and tabs).
- `src/billwatch/clauses.py`: split bill text into clauses / schedule items with Part and Division.
- `src/billwatch/analyse.py`: rule engine, EM Statement of Compatibility rights, score.
- `src/billwatch/rules.yaml`: default rules. User override: `$BILLWATCH_HOME/rules.yaml`.
- `src/billwatch/store.py`: SQLite.
- `src/billwatch/cli.py`: Typer commands. Every command an agent uses has `--json` (stdout only; progress to stderr).
- `src/billwatch/diff.py`: clause-by-clause comparison of versions, flags gained/lost.
- `.impeccable.md`: design context for the public site (users, calm/factual editorial-record personality, WCAG 2.2 AA, principles). Read it before any site design change. `docs/design/jtbd-and-critique.md` has the jobs-to-be-done analysis.
- `src/billwatch/static/fonts/`: Newsreader + Atkinson Hyperlegible Next (OFL, licences beside them), copied into the site by `build`.
- `src/billwatch/in_short.py`: the bill page's "In short" summary. Fixed sentence patterns filled only from stored facts (clause 1 Act name, schedule Act headings, repeal items, type/sponsor/portfolio, progress, checks). No free text and no AI model: our own factual sentences, so no copy or adaptation of APH text (CC BY-NC-ND). Add a pattern only with a test.
- `src/billwatch/site.py`: static site generator (`billwatch site`). Bill pages answer the visitor's questions in order (status + 5-step track, what billwatch found as plain sentences from each rule's `plain` field, what you can do), then the detail. Escape every APH value with `e()`; relative links via `{root}`; no inline scripts (strict CSP in `_HEADERS`); APH attribution + disclaimer in every page footer. Same JSON shapes as the CLI `--json`.
- `docs/publishing.md` + `scripts/publish.sh`: fetch → site → wrangler deploy to Cloudflare Pages via the compose `publish` profile (runs on a home server; GitHub runners are blocked by the APH firewall).
- `scripts/build_pdf.py`: renders `README.md` to the user PDF. Change the README, never the PDF.
- `Dockerfile`, `docker-compose.yml`, `docker/entrypoint.sh`: hardened container (non-root, read-only, no capabilities, no ports); seeds an empty volume with `seed --if-empty`. Keep these restrictions.
- `docs/self-hosting.md`: security advice and VPS / home-server steps. User-facing security advice lives here and in the README "Security" section.
- `.github/workflows/release.yml`: on a GitHub release, builds the image for amd64 and arm64 and pushes `ghcr.io/nospi/billwatch`.
- Snapshots: `billwatch snapshot` -> attach `billwatch.db.gz`, `.sha256` and `manifest.json` to the release; `seed` downloads `releases/latest/download/billwatch.db.gz`.
- `AGENTS.md`: instructions for agents that use the tool. Update it when a command or JSON field changes.

## Conventions

- Python 3.12, `uv`, `ruff` (line length 100), `pytest`. Run `uv run pytest -q && uv run ruff check src`.
- Tests use small synthetic fixtures. Do not commit APH documents.
- Australian English in user-facing text. Git conventional commits.
- Site copy: after any wording change, build the site and run `uv run python scripts/readability.py site`. Our words must stay at grade 7 or lower; `tests/test_site.py` enforces it on the synthetic site. Rule `plain` and `why` fields in `rules.yaml` are public copy too.
