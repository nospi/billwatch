# billwatch

billwatch watches the bills in the Parliament of Australia for you. It tells you when a new bill gives the government new powers, when a bill changes, and when you can still make a submission to a committee. It runs on your own computer, and you start it when you want an update.

## Why it exists

The Australian Criminal Intelligence Commission Bill 2026 went into Parliament on 25 March 2026. A parliamentary committee asked for public submissions until 5 June. The bill lets the Attorney-General, not a court, issue search warrants, and it removes the privilege against self-incrimination in compulsory examinations. Most people heard about it in November, when the time for submissions was over.

The government publishes all of this information, but it does not give you a simple way to watch it. billwatch does that work.

## What billwatch does

1. **Finds new bills.** It reads the list of bills on the Parliament website (aph.gov.au), from the House and from the Senate.
2. **Reads the bill text.** It downloads the text of each bill and its explanatory memorandum (EM), and divides the bill into clauses.
3. **Flags powers.** It checks each clause against a list of rules. Examples: compulsory questioning, warrants issued by a minister, secret (covert) powers, immunity for officials, secrecy offences, digital ID. Each flag gives the clause number and a quote, so you can find it in the bill.
4. **Lists the rights the government says the bill limits.** Each government bill has a "Statement of Compatibility with Human Rights" in its EM. billwatch lists the rights that the statement names, for example privacy or a fair trial.
5. **Watches every change.** It keeps every version of every bill. When a bill is amended, it shows which clauses changed and which flags appeared or went away.
6. **Watches submission deadlines.** It reads the list of committee inquiries and shows when submissions close for each bill.
7. **Shows you what is new.** A bill is marked **unread** when it is new, when it moves to a new stage, when a new version appears, or when an inquiry opens.

> **A flag is a reason to read a clause. It is not a legal opinion.** billwatch finds words and patterns. It does not decide whether a bill is good or bad. A person must read the clause and decide.

## Install

You need a computer with Linux, macOS or Windows, and an internet connection.

1. Install `uv`, a small tool that installs Python programs.
    - Linux or macOS: open a terminal and type `curl -LsSf https://astral.sh/uv/install.sh | sh`
    - Windows: open PowerShell and type `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Close the terminal and open it again.
3. Type `uv tool install git+https://github.com/nospi/billwatch`
4. Type `billwatch --help`. If you see a list of commands, the install is correct.

If you have the billwatch folder as a zip file, you can install from it: unzip it, go into the folder in the terminal (for example `cd Downloads/billwatch`), and type `uv tool install .` (note the full stop at the end).

To update billwatch later, type `uv tool upgrade billwatch`.

## First run

Type:

```bash
billwatch fetch
```

The first run takes the bills from the last 30 days, and all current committee inquiries. It takes about 5 minutes. billwatch waits 1 second between requests so that it does not put load on the Parliament website.

If you want the full history of the current Parliament (about 300 bills, from July 2025), type `billwatch backfill`. This takes about 45 minutes. You can stop it with Ctrl+C and start it again later. It continues from where it stopped.

## A weekly routine

Do these steps once or twice a week, or when Parliament sits.

1. `billwatch fetch` gets the new bills, the stage changes and the deadlines.
2. `billwatch deadlines` shows the inquiries into bills that still accept submissions, soonest first.
3. `billwatch list --unread` shows what changed since you last looked, with the highest score first.
4. `billwatch show r7454` shows the full report for one bill. Use the bill ID from the list.
5. `billwatch gained` shows the bills that got new powers by amendment.

To save a report as a file that you can send to a person, type `billwatch show r7454 --markdown > report.md`.

## How to read a report

A report from `billwatch show` has these parts:

| Part | What it tells you |
|---|---|
| Summary | The official summary from the Parliament website. |
| Progress | Each stage of the bill, with dates. |
| Committee inquiries | The committee, the date submissions close, the days left, and a link to make a submission. |
| Rights | The rights that the government's own Statement of Compatibility names. "Limits" means a sentence in the statement says the bill limits that right. |
| Flags | Each rule that matched, the clause number, where the clause is in the bill, and a quote. |

**Score.** The score adds the weight of each rule that matched, plus 1 for each right that the EM says the bill limits. It puts the bills in order. It does not measure how bad a bill is. A bill with a score of 0 can still be important.

**Bill IDs.** Bills that start in the House have IDs like `r7454`. Bills that start in the Senate have IDs like `s1532`. The same ID is in the address of the bill page on aph.gov.au.

## Changes between versions

Parliament prints a bill again when it is amended: first reading, third reading, and the final text "as passed". billwatch keeps each print.

- `billwatch diff r7512` compares the last two versions. It shows the flags that the new version gained or lost, and then each changed clause word by word.
- `billwatch diff r7512 --from first-reps --to aspassed` compares two named versions.
- `billwatch gained` lists every bill whose final text has flags that the first text did not have.

Example: the Online Safety Amendment (Strengthening Enforcement for the Social Media Minimum Age) Bill 2026 was amended in the Senate. The final text added compulsory examinations on oath (new sections 63HA to 63HC) and removed the privilege against self-incrimination for them (new section 63HG). The bill as first introduced did not have these sections.

## Use billwatch with an AI assistant

billwatch can give all its output as JSON, which AI assistants can read. Add `--json` to `fetch`, `list`, `show`, `diff`, `gained` or `deadlines`.

The file `AGENTS.md` in the billwatch folder tells an AI assistant (for example Claude Code, Codex or Cursor) how to use billwatch: which commands to run, what the fields mean, and the rules it must follow. If you use one of these tools, open it in the billwatch folder and ask, for example, "What bills should I know about this week?" or "Which inquiries close this month, and what powers do those bills contain?"

## Change the rules

The rules are in a plain text file. To see them, type `billwatch rules`.

To change them:

1. Copy `src/billwatch/rules.yaml` to your billwatch data folder (see "Your data" below) with the name `rules.yaml`.
2. Edit the file. Each rule has an ID, a label, a weight, a short reason, and a list of search patterns.
3. Type `billwatch analyse --all` to check all stored bills again with the new rules. This uses the stored files and does not connect to the internet.

## Your data

billwatch keeps everything on your computer, in one folder:

- Linux and macOS: `~/.local/share/billwatch`
- Windows: `C:\Users\<you>\.local\share\billwatch`

To use a different folder, set the environment variable `BILLWATCH_HOME`. The folder contains `billwatch.db` (a database of bills, versions, clauses and inquiries) and `cache/` (the downloaded documents). The full current Parliament uses about 300 MB.

billwatch sends no data about you anywhere. It only downloads public pages and documents from aph.gov.au.

## Limits

- Only Commonwealth bills. State and territory parliaments are not included.
- The rules find words, not meaning. They miss powers that are written in unusual words. They also flag clauses that protect a right, for example a clause that keeps legal professional privilege. Always read the clause.
- Some powers are visible only from the structure of a bill, for example "people who are not suspects can be examined". The rules do not find these well.
- Only current committee inquiries. When an inquiry finishes, it leaves the list. Some joint committee reviews have titles that do not contain the bill title, so billwatch cannot link them to the bill.
- Proposed amendments that were not agreed are not stored. Only printed versions of the bill are.
- The Parliament website has a firewall that blocks programs. billwatch identifies itself as "billwatch" and waits between requests. If the website changes, billwatch can stop working until it is updated.

## Command reference

| Command | What it does |
|---|---|
| `billwatch fetch` | Gets new bills, stage changes and inquiry deadlines. |
| `billwatch deadlines` | Lists open inquiries into bills, soonest first. Add `--all` for every inquiry. |
| `billwatch list` | Lists bills from the last 30 days, highest score first. Options: `--unread`, `--days 90`, `--min-score 5`, `--flag covert-powers`. |
| `billwatch show <id>` | Shows the full report for one bill, and marks it as read. |
| `billwatch diff <id>` | Compares two versions of a bill. |
| `billwatch gained` | Lists bills that got new flags by amendment. |
| `billwatch add <id>` | Gets one bill now, however old it is. |
| `billwatch backfill` | Stores every bill of the current Parliament. Add `--since 2022-07-26` to go further back. |
| `billwatch read <id>` | Marks a bill as read. Add `--unread` to mark it as unread, or `--all` for every bill. |
| `billwatch rules` | Lists the rules and their weights. |
| `billwatch analyse --all` | Checks all stored bills again, for example after you change the rules. |
| `billwatch reindex` | Divides all stored documents into clauses again, after a program update. |

Add `--help` to any command to see all its options.

## Licence and source

billwatch is free software under the MIT licence (see `LICENSE`). The source code is at <https://github.com/nospi/billwatch>. Reports of problems and improvements to the rules are welcome there.
