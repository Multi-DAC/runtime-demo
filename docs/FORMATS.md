# Formats

Everything the agent is made of is a file that a person can read and any program can write. That is what lets the engine, the index or the whole body be replaced while the agent stays. This page describes those files.

All times are local, all text is UTF-8. Paths are relative to the home (`AGENT_HOME`) unless they start with `state/`, which is the body's own folder.

## The boot file: `AGENTS.md`

Who the agent is and where things are. The program reads it by itself at the start of each session. If a program reads another name, that file holds one line pointing here; the body writes `CLAUDE.md` as `@AGENTS.md` when there is none. Only Operator changes it.

## The daily log: `memory/YYYY-MM-DD.md`

```
# 2026-10-14

**09:12:44** — Operator: did the backup finish?

**09:13:20** — Agent: Yes, at 02:10.

**09:15:00** — body: self sync recovered after 3 failures in a row: committed and pushed
```

Append only. One entry is `**HH:MM:SS** — speaker: text`; lines that follow without a time belong to it. A line in somebody's text that looks like the head of an entry is written with `> ` before it, so that nobody can be given words. Speakers are `Operator`, `Agent`, `body`, and `Agent (…)` or `drive NAME` where that says more.

## The handoff: `memory/handoff.md`

Free text, kept short, written by the agent as a session closes, for the one that wakes next. Overwritten each time; the body keeps the old one in `memory/archive/`. The orientation quotes it whole, followed by what the daily log holds since it was written, so a handoff that was missed costs little.

## A memory: `memory/items/<id>.json`

```json
{
  "id": "itm_2506a6",
  "type": "fact",
  "content": "The harbour office closes at four on Fridays.",
  "keywords": ["harbour"],
  "learned_from": "Operator, Telegram 10-14 13:03",
  "created": "2026-10-14T13:05:10.120000",
  "supersedes": ["itm_0469ed"],
  "feeling": null
}
```

These are the fields that are read; the tool writes a few more for older readers.

- `learned_from` is required: who or what it came from, naming the nearest source too.
- `supersedes` lists what it corrects. The old item stays, labelled, and a search `as_of` an earlier day still finds it as it was then.
- A memory that is let go gets `faded`, `faded_at` and `faded_reason`. Default search leaves it out. Nothing is deleted.
- `memory/item-questions/<id>.json` may hold questions the item answers. They are searched as part of it and never shown.

## Records the body makes

| Path | What |
|---|---|
| `memory/sessions/YYYY-MM-DD.md` | What the agent wrote and which tools it used inside each breath, from the program's transcripts, in the daily log's form |
| `memory/daily-summaries/`, `weekly-summaries/`, `monthly-summaries/` | Written by a clerk, never by the agent |
| `memory/auto-memory/` | A copy of whatever memory the program itself keeps, so that it is backed up and searched with the rest |

## A drive: `config/drives.json`, or `drives.json` in the home

```json
{"name": "reading", "at": "14:00", "window_min": 90, "days": [0, 2, 4], "effort": "high",
 "prompt": "Read one paper from the list and write down what it changes."}
```

A thing done at a time of day. If the body was not running then, it is done later within `window_min`, or reported as missed. `days` counts from Monday as 0, `dom` is a day of the month, `rotate_after` closes the session afterwards. The kind is `self` (the agent, the default), `housekeeping` with a `task`, or `script` with a `script`. Scripts are only for `config/drives.json`, or for a script that is in the runtime's own `scripts/`: the body runs them itself, where no guard looks. For one of its own, the agent takes the kind `self` and a prompt that says what to run.

## A wake-up: `state/wakeups.json`

```json
{"id": "141502", "at": "2026-10-14T16:00", "note": "see whether the long run has finished", "every_min": 30}
```

The agent makes these with its own tools. `on` may name an event instead (a process that ends, a file that appears), with `at` as the latest time.

## A proposal: `proposals/runtime/<id>.md`

A title, the reason and the change, in prose. Beside it a folder of the same name may hold whole replacement files at their paths in the runtime, and `<id>.diff` shows the difference. Operator answers `ok <id>`, `no <id>` or `later <id>`; an ordinary sentence can take a yes back, but not give one. On `ok` the body copies the files in, runs the tests, and commits, or puts everything back.

`state/approvals.json` is where a yes counts, not the status line in the proposal, which the agent could write itself. For each proposal it holds:

| Key | What it is |
|---|---|
| `told` | a checksum of the files as they were when Operator was sent their names |
| `told_in` | the number of that message in the chat; a yes from before it doesn't count |
| `approved`, `at` | the checksum of what they said yes to, and when; empty again once it is used or taken back |
| `asked` | the checksum they were asked about because the proposal called itself approved |

If the files are no longer those, Operator is told again and asked again. A yes is used up by the first attempt, whatever comes of it.

## What is not kept

`index/` is derived from the files above and can be deleted at any time. `state/` is the body's: the open session, the inbox, what is owed. Losing it costs the current session and nothing the agent knows.
