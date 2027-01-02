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
  "said": {"words": "they close at four on fridays", "at": "2026-10-14T13:03:22"},
  "outside": true,
  "holds_until": "2027-06-30",
  "created": "2026-10-14T13:05:10.120000",
  "supersedes": ["itm_0469ed"],
  "feeling": null
}
```

These are the fields that are read; the tool writes a few more for older readers.

- `learned_from` is required: who or what it came from, naming the nearest source too.
- `said` is there when it rests on words of Operator's: the whole sentence, and the message it was found in. Only the body writes it, after it has looked them up. What the memory says is still the agent's, so both are shown.
- `outside` marks what came from where a stranger could have put it. It is shown with the memory, and such a memory never comes back by itself as a reminder.
- `holds_until` is the last day on which it is expected to be true.
- `supersedes` lists what it corrects. The old item stays, labelled, and a search `as_of` an earlier day still finds it as it was then.
- A memory that is let go gets `faded`, `faded_at` and `faded_reason`. Default search leaves it out. Nothing is deleted; only Operator can have words erased (`scripts/erase.py`, or the page).
- `memory/item-questions/<id>.json` may hold questions the item answers. They are searched as part of it and never shown.

## What Operator wants kept to: `memory/standing.md`

Free text, one rule to a line, in Operator's own words and with the day. The agent keeps it. A new session's orientation quotes it whole, and again after a compaction, because a summary seldom keeps the words.

`memory/goals.md` is quoted in the same way at the start of a session, if the agent keeps one.

## How the agent talks: `identity/voice.md`

```markdown
---
mind: claude-opus-5-6
kept: 2027-01-01
---

> rain on the market, sold 3 cups

Three cups in the rain is still three cups. I hope you got home dry.
```

The body writes it when a mind takes over that has never run here: up to eight exchanges from the log that were only talk. The mind that goes chooses them, by number, from two dozen that the body has looked out. If it can't be asked, a rule takes one of each day, by the mind that talked most, and only where the file isn't there yet. The orientation quotes it to any other mind than the one named on top. The agent or you may put in better ones, or a few sentences instead; the body itself writes over them only when the mind that goes chooses anew. Without the `mind:` line every mind is shown it.

## A letter to the next mind: `identity/letters/<date and time>-<mind>.md`

```markdown
---
from: claude-opus-5-6
to: claude-haiku-5-5
written: 2027-01-01
---

Take up the thing itself first, and don't explain the joke. …
```

Written in the last breath of the mind that goes: what the next one wouldn't find in the files or would read wrongly there. The newest is put before any mind but its writer for a week. After that, search finds it like the rest of `identity/`. You can read them too.

## Which reminders a mind gets: `parts.json`

```json
{"*": {"resurfacing": false}, "claude-opus-*": {"timeline": false}}
```

[PARTS.md](PARTS.md) says what there is.

## What was brought along: `memory/imported/<name>/`

Markdown, one file for each conversation or note of another assistant, dated. Search finds it as imported. None of it is the agent's own memory until the agent writes it down as one.

## A skill: `.claude/skills/<name>/SKILL.md`, or `.agents/skills/` for most engines

```markdown
---
name: weekly-report
description: "Writes the harbour's weekly report. Open it when the report is due or somebody asks for the harbour's figures."
metadata:
  done: "2026-12-07, at the third try"
  made: "2026-12-07"
---

1. `python fetch.py --iso-week 2026-50`, in this folder. …
```

The open form of [agentskills.io](https://agentskills.io/specification): `description` is all that the mind sees until it opens the skill. `done` says when the work was done that it comes from; in a clerk's draft it is `seen`, the times at which the records show it. Scripts lie beside it. `trial.json` beside it holds cases for `scripts/trial.py --skill`.

`tools/skill-drafts/` holds what a clerk suggests, `tools/skills-aside/` what was put away. [SKILLS.md](SKILLS.md) says how they come about.

## Records the body makes

| Path | What |
|---|---|
| `memory/sessions/YYYY-MM-DD.md` | What the agent wrote and which tools it used inside each breath, from the program's transcripts, in the daily log's form. `tool (failed)` is what a call that failed answered, in short. Where a program's transcripts can't be read, the guard notes the calls in `state/calls/`, and they get here from there. An entry holds the first 2,000 characters of what was said and 4,000 of what was thought; the full transcripts go into the locked copies, if there are any |
| `memory/daily-summaries/`, `weekly-summaries/`, `monthly-summaries/` | Written by a clerk, never by the agent |
| `memory/exams/` | How each exam came out ([EXAM.md](EXAM.md)). It names what was missed, so a copy in which an exam is held has none of them |
| `memory/auto-memory/` | A copy of whatever memory the program itself keeps, so that it is backed up and searched with the rest |

## A drive: `config/drives.json`, or `drives.json` in the home

```json
{"name": "reading", "at": "14:00", "window_min": 90, "days": [0, 2, 4], "effort": "high",
 "prompt": "Read one paper from the list and write down what it changes."}
```

A thing done at a time of day. If the body was not running then, it is done later within `window_min`, or reported as missed. `days` counts from Monday as 0, `dom` is a day of the month, `rotate_after` closes the session afterwards. The kind is `self` (the agent, the default), `housekeeping` with a `task`, or `script` with a `script`. Scripts are only for `config/drives.json`, or for a script that is in the runtime's own `scripts/`: the body runs them itself, where no guard looks. For one of its own, the agent takes the kind `self` and a prompt that says what to run.

`"if": "tools/new_mail.py"` names a check in the home, which the body runs first, for a minute at most and with none of the body's keys. Exit code 0 fires the drive, and what the check printed stands in the prompt; 1 lets it pass; anything else fires it with a word that the check is broken. A watch every ten minutes then costs a breath only when there is something. `part` ties a drive to a switch in `parts.json`.

## A wake-up: `state/wakeups.json`

```json
{"id": "141502", "at": "2026-10-14T16:00", "note": "see whether the long run has finished", "every_min": 30}
```

The agent makes these with its own tools. The body makes one itself, with `"first": true`, for the hello of the first day. `on` may name an event instead (a process that ends, a file that appears), with `at` as the latest time. `if` is a check as above.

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

`index/` is derived from the files above and can be deleted at any time.

`state/` is the body's: the open session, what is owed, and `body.db` with every message of both sides, whole. The agent's memory does without it, but three things are only there: the rest of a message that was longer than the 6,000 characters the daily log takes, the words by which a quote of Operator's is checked, and the conversation as the page shows it. It is not in the home's repository. The locked copies have it.

`state/exams/` has the paper of the newest exam (`paper.json`: the commit it is about, the questions with their sources, the old mind's answers) and each result with every answer. `state/records.json` says how far the morning's look at the records has come, and `state/sealed.json` which of the programs' session files are in which locked copy.
