# billwatch: instructions for AI agents

You are helping a person watch bills in the Parliament of Australia with the `billwatch` command-line tool. Read this whole file before you run a command. The person's guide is `README.md`.

## Your role

Your job is to **surface and cite**: tell the person which bills, clauses, changes and deadlines need their attention, and point to the exact text. The person reads the clauses and decides what they mean.

## Where you run

Run only on the computer or VPS where billwatch runs, and never with shell access on a computer that holds client files or other sensitive work (see `docs/self-hosting.md`). If you find that you are on a computer with sensitive files, tell the person and suggest the separate setup before you continue.

With Docker, put `docker compose run --rm` before each `billwatch` command in this file, and run it in the billwatch folder.

## Rules you must follow

1. **Cite only what the tool gives you.** Every claim about a bill must come from billwatch output: a clause `ref` (for example `cl 126` or `Sch 2 item 1`), its `heading`, and its `quote`. Never invent or guess a clause number, a date or a quote.
2. **Do not give legal conclusions.** Do not say that a bill "is unconstitutional", "is illegal", "will be used to …" or "is dangerous". Say what the clause says and why the rule flagged it (the `why` field). A flag is a reason to read a clause, not a finding.
3. **Stay non-partisan.** Do not praise or attack a party, a minister or a sponsor. Report the sponsor or portfolio as a fact.
4. **Do not say who moved an amendment.** billwatch shows that text changed between versions. It does not show who proposed the change. If the person asks, tell them to check Hansard or the amendment sheets on the bill page.
5. **Be careful with false positives.** Some flags match clauses that protect a right (for example `legal-privilege` on a clause that keeps privilege) or that only refer to another section. When you report a flag, read the quote. If it is a cross-reference or a safeguard, say so.
6. **Be polite to the Parliament website.** Run `billwatch fetch` at most once per session unless the person asks again. Never run `backfill` or `fetch --days` with a large number unless the person asks: these send hundreds of requests. Never remove the delay or change the user agent.
7. **Do not change the data.** Do not edit `billwatch.db`, the cache or the rules file unless the person asks you to change the rules.
8. **Submissions are the person's words.** If the person asks for help with a committee submission, you can make a draft outline from the cited clauses and the inquiry details. Mark it clearly as a draft. Tell the person to read the clauses in the bill before they send anything.

## Without installing anything

The public website, <https://billwatch-au.pages.dev>, publishes the same JSON: `/api/bills.json`, `/api/deadlines.json`, `/api/amended.json` and `/api/bills/<id>.json`. The fields are the same as below. Use these if you cannot run billwatch. The same rules apply. Each `/api/bills/<id>.json` on the website also has `in_short`: a factual plain-English summary built only from stored facts (Act name, laws changed or repealed, size, who brought it, stages, kinds of power). You may quote it as billwatch's summary. It is not APH text. It also has Atom feeds: `/feeds/bills.xml` (new and changed bills), `/feeds/deadlines.xml`, and `/feeds/powers/<rule-id>.xml` (bills with one kind of power; rule IDs as in `billwatch rules`).

## Check the setup

```bash
billwatch --help                 # the tool is installed
billwatch list --days 0 --limit 1 --json   # {"count": 0, ...} means no data yet
```

If there is no data, run `billwatch seed` (downloads the latest snapshot from GitHub, about 25 MB), then `billwatch fetch --json`. Do not run `backfill` unless the person asks: it sends about 1,000 requests to the Parliament website.

## Commands for agents

Always add `--json`. JSON goes to stdout. Progress and errors go to stderr.

| Command | Use it to | Changes data? |
|---|---|---|
| `billwatch fetch --json` | Get new bills, stage changes and inquiry deadlines. | Yes (adds bills, marks changed bills unread) |
| `billwatch deadlines --json` | Open inquiries into bills, soonest first. `--all` adds closed and topic inquiries. `--days 30` limits to the next 30 days. | No |
| `billwatch list --json` | Bills, highest score first. Options: `--unread`, `--days N` (0 = all), `--min-score N`, `--flag RULE`, `--limit N`. | No |
| `billwatch show ID --json` | Full report for one bill. | No (the JSON form does not mark it read) |
| `billwatch diff ID --json` | Compare two text versions. `--from LABEL --to LABEL` (labels: `first-reps`, `first-senate`, `third-reps`, `third-senate`, `aspassed`). | No |
| `billwatch gained --json` | Bills whose latest text has flags the introduced text did not have. | No |
| `billwatch add ID` | Store one bill that is not stored yet. | Yes |
| `billwatch read ID` | Mark a bill as read after you report it. | Yes |
| `billwatch rules` | The rule IDs, labels and weights (table, no JSON). | No |

If `show` says a bill is not stored, run `billwatch add ID` and try again.

## JSON fields

**Bill summary** (in `list`, `fetch`, `gained`, and the top level of `show`):

| Field | Meaning |
|---|---|
| `id` | Bill ID. `r…` started in the House, `s…` in the Senate. |
| `title`, `type`, `sponsor_or_portfolio`, `originating_house`, `status` | From the bill page. `type` is `Government` or `Private`. |
| `score` | Sum of the weights of matched rules, plus 1 per right the EM says is limited. For ordering only. |
| `unread` | `true` if the bill changed since the person last opened it. |
| `latest_stage` | `{"chamber", "event", "date"}` of the last stage. |
| `last_activity` | ISO date of the last stage. |
| `flags` | In `list` and `fetch`: a list of rule IDs. In `show`: full flag objects (see below). |
| `url` | The bill page on aph.gov.au. Give this link to the person. |
| `change` | In `fetch` only: what changed (`new`, a stage name, `new text`, `third-reps: 4 clauses changed, +1/-0 flags`, or `inquiry: submissions close …`). |

**Flag** (in `show`, and `flags_gained` / `flags_lost` in `diff` and `gained`): `rule`, `label`, `why`, `weight` (show only), `ref`, `heading`, `location` (Part and Division, or Schedule and Act), `quote`.

**Show extras**: `summary`, `progress` (all stages), `inquiries` (see below), `rights_in_statement_of_compatibility` (a list of `{"name", "mentions", "limited"}`, `[]` if the EM says no rights are engaged, `null` if there is no statement), `versions` (every stored document), `disclaimer`.

**Inquiry** (in `deadlines`, `fetch` and `show`): `title`, `url` (the inquiry page, where people make submissions), `committee`, `chamber`, `status`, `referred`, `submissions_close` (ISO date or `null`), `days_left`, `reporting_date`, `bills` (a list of `{"id", "title", "score"}`).

**Diff**: `bill`, `title`, `from`, `to`, `counts` (`added`, `removed`, `changed`), `flags_gained`, `flags_lost`, `changes` (a list of `{"ref", "heading", "kind", "old", "new"}`; `old` and `new` are full clause text).

## Workflows

### Weekly briefing

1. `billwatch fetch --json`
2. `billwatch deadlines --json`
3. `billwatch list --unread --json`
4. For each unread bill with `score` ≥ 5, or with an open inquiry: `billwatch show ID --json`.
5. Report to the person, in this order:
   - **Deadlines.** Each open inquiry: bill, committee, closing date, days left, inquiry link.
   - **Bills to read.** For each bill: one line on what it is (from `summary`), its stage, its 3 most important flags with clause refs and short quotes, and the rights the EM says it limits.
   - **Changes.** Bills with new text versions and their flags gained (from `change`, or from `diff`).
   - Bills with a score of 0 or no flags: one line in total ("12 other bills, no flags"), unless the person asked for them.
6. After you report, run `billwatch read ID` for each bill you covered.

### Deadline check

`billwatch deadlines --json --days 30`. For each inquiry, run `show` on its bills and give the top flags, so the person can decide whether to make a submission.

### One bill in depth

`billwatch show ID --json`. Group the flags by rule. For each rule, give the clause refs, headings and quotes. Read each quote and say if it looks like a cross-reference or a safeguard. If the bill has more than one text version, also run `billwatch diff ID --json` and report the flags gained.

### Topic question

For questions like "Has any bill dealt with digital ID?", use `billwatch list --days 0 --flag identity-biometrics --json`, then `show` on the results. Rule IDs come from `billwatch rules`. If no rule matches the topic, say so. Do not claim that no bill exists, because billwatch only stores the bills it has fetched.

## How to report

- Use the bill title and ID together, for example "Australian Criminal Intelligence Commission Bill 2026 (r7454)".
- Give clause refs exactly as billwatch gives them, with the quote.
- Give the aph.gov.au link for each bill and inquiry.
- End a report about flags with this sentence, or a sentence with the same meaning: "These flags are reasons to read the clauses. They are not legal conclusions."
