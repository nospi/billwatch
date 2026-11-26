# billwatch

Watch federal bills in the Parliament of Australia. billwatch flags coercive powers and cites the clauses. It runs on demand from the command line. All analysis runs on your machine. No AI model and no external service, apart from the APH website.

The purpose: tell people about bills like the Australian Criminal Intelligence Commission Bill 2026 while they can still act. That bill was introduced on 25 March 2026 and had a committee inquiry that closed on 5 June. Most people heard about it in November.

## What it does

1. Reads the ParlInfo bills feed (about 500 House and Senate bills, newest update first).
2. For each new or changed bill, reads the APH bill page: type, sponsor or portfolio, status, summary, progress, documents.
3. Downloads the latest bill text and the explanatory memorandum (EM) as `.docx`, and caches them.
4. Splits the bill into clauses and schedule items. Then it runs the rules in `rules.yaml` on each clause. Every flag has a clause citation and a quote.
5. Reads the EM's Statement of Compatibility with Human Rights. It lists the rights that the government itself says the bill engages or limits.
6. Gives each bill a score and marks it **unread** when it is new, when its stage changes, or when a new version of its text appears.
7. Keeps **every version** of every bill text and EM, split into clauses (or EM paragraph groups). Stored versions are never changed. When a new text version appears (for example the third-reading print after amendments), it compares the clauses with the previous version and reports which flags were gained or lost.

A flag is a reason to read a clause. It is not a legal conclusion.

## Install

```bash
uv sync
uv run billwatch --help
# or install it as a command:
uv tool install --editable .
```

## Use

```bash
billwatch fetch                 # new and changed bills (first run: last 30 days)
billwatch fetch --days 90       # wider first-run window
billwatch list --unread         # what changed since you last looked, highest score first
billwatch list --flag non-judicial-warrant
billwatch show r7454            # full report for one bill (marks it as read)
billwatch show r7454 --markdown > acic.md   # to share or paste
billwatch add r7454 s1532       # fetch specific bills, however old
billwatch rules                 # the flag rules and their weights
billwatch analyse --all         # re-run rules after you edit them (uses the cache)
billwatch read --all            # mark everything as read
billwatch diff r7238            # compare the last two text versions: flags gained/lost, then clause changes
billwatch diff r7238 --from first-reps --to aspassed
billwatch backfill              # store every bill of the 48th Parliament, all versions (resumable)
billwatch backfill --since 2022-07-26   # go further back
billwatch gained                # bills that gained flags by amendment (introduced text -> latest text)
billwatch reindex               # split all stored versions again from the cache, after a parser change
```

Bill IDs are on the APH site: `r` for bills from the House, `s` for bills from the Senate.

## Score

The score is the sum of the weights of each rule that matches at least once, plus 1 for each right that the EM says the bill limits. It sorts the list. It does not measure how bad a bill is.

## Change the rules

Copy `src/billwatch/rules.yaml` to `$BILLWATCH_HOME/rules.yaml` and edit it. Then run `billwatch analyse --all`. Each rule has an id, a label, a weight, a one-line "why", and a list of case-insensitive regular expressions.

## Data

`$BILLWATCH_HOME` (default `~/.local/share/billwatch`) contains `billwatch.db` (SQLite) and `cache/` (downloaded documents).

Tables: `bills` (latest state and analysis), `versions` (one row per document version, never changed), `chunks` (clauses of a bill version, or paragraph groups of an EM). Chunks are the unit for search.

## Notes on access

The APH firewall rejects non-browser user agents. billwatch sends a browser user agent with a `billwatch/0.1` suffix, waits 1 second between requests, and caches every document. A normal fetch makes 1 request per changed bill, plus 2 for each new document. If you run it at scale, ask APH for permission or an API.

## Limits

- Commonwealth bills only. No state parliaments yet.
- Rules match words, not meaning. They miss powers written in unusual words. They also flag clauses that protect a right (for example, a clause that keeps legal professional privilege). Read the clause.
- Some powers are visible only from the structure of a bill, for example "examinations of people who are not suspects". Regular expressions do not find these well.
- Committee inquiries, submission deadlines and Senate Scrutiny of Bills digests are not read yet.
- `diff` matches clauses by number. If a version renumbers clauses, the comparison shows them as changed, added or removed. Commonwealth drafting usually inserts new clauses as "162A", so this is rare before assent.
- Amendment sheets (proposed amendments) are not stored yet. Only the printed versions of the bill text are.
- The APH feed date is the date a bill was created, not its last change. `fetch` finds stage changes by re-reading the page of every stored bill that is still before Parliament (turn off with `--no-recheck`). Bills you never stored are not rechecked.
