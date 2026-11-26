# billwatch

On-demand CLI that watches Commonwealth bills (APH), flags coercive powers with clause citations, and lists the rights the EM says a bill limits. Read `README.md` first.

## Doctrine

- **Cite, never conclude.** Every flag points at a clause and quotes it. The tool never writes "this bill is bad" or a legal opinion. A lawyer or reader draws the conclusion. Keep the disclaimer in `show` output.
- **Local and deterministic.** No LLM in the analysis path. If one is added later, it must be optional, must quote clause references from the rule hits, and must never replace them.
- **Be polite to APH.** One request per second (`aph.DELAY`), cache every document, fetch only bills whose feed timestamp changed. Do not remove the `billwatch` suffix from the user agent.

## Layout

- `src/billwatch/aph.py`: feed, bill page parser, document picker, download cache.
- `src/billwatch/docx.py`: `.docx` to paragraphs (handles non-breaking hyphens and tabs).
- `src/billwatch/clauses.py`: split bill text into clauses / schedule items with Part and Division.
- `src/billwatch/analyse.py`: rule engine, EM Statement of Compatibility rights, score.
- `src/billwatch/rules.yaml`: default rules. User override: `$BILLWATCH_HOME/rules.yaml`.
- `src/billwatch/store.py`: SQLite.
- `src/billwatch/cli.py`: Typer commands.

## Conventions

- Python 3.12, `uv`, `ruff` (line length 100), `pytest`. Run `uv run pytest -q && uv run ruff check src`.
- Tests use small synthetic fixtures. Do not commit APH documents.
- Australian English in user-facing text. Git conventional commits.
