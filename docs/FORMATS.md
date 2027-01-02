# File formats

Everything that makes up the agent is a file you can read and any program can write. That is why the model, the index or the whole runtime can be replaced.

Times are local, text is UTF-8. Paths are relative to the agent home (`AGENT_HOME`), except `state/`, which belongs to the runtime.

| File | What it is | Written by |
|---|---|---|
| `AGENTS.md` | Who the agent is and where things are. Read at every session start | You |
| `memory/standing.md` | [Rules you gave](#rules), in your words, one per line with the date | Agent |
| `memory/goals.md` | What it is working toward (optional) | Agent |
| `memory/handoff.md` | Note to the next session. Old ones go to `memory/archive/` | Agent |
| `memory/YYYY-MM-DD.md` | [Daily log](#daily-log) | Runtime |
| `memory/items/<id>.json` | [A memory](#memory) | Agent |
| `memory/projects/<name>.md` | [A project](#project). Closed ones go to `memory/projects/closed/` | Agent |
| `memory/outcomes/<id>.json` | [What the agent expected](#outcome), and what happened | Agent |
| `memory/promises/<id>.json` | [What the agent promised](#promise), until it is kept or withdrawn | Agent |
| `memory/overlooked.json` | [What was said and may not be on record](#overlooked) | Runtime |
| `identity/voice.md`, `identity/letters/` | [Voice samples](#voice-samples-identityvoicemd) and [letters](#letters-identityletters) | Outgoing model |
| `.claude/skills/<name>/` or `.agents/skills/<name>/` | [A skill](#skill) | Agent |
| `drives.json` | [Scheduled tasks](#scheduled-task) | Agent |
| `parts.json` | [Prompt aid switches](PARTS.md#switch-them) | You or agent |
| `proposals/runtime/<id>.md` | [A proposed runtime change](#proposal) | Agent |

If a program reads another boot file, that file points to `AGENTS.md`. For Claude Code, `CLAUDE.md` contains `@AGENTS.md`.

## Versions

Memories, outcomes and promises carry `"format": 2`. A file without the field is version 1, from before January 2027.

- **Old homes need no conversion.** New fields are optional, and every reader works without them. A home written by version 1 is part of the tests.
- **Nothing is rewritten.** A record changes only when something is added to it. That makes every step reversible: an older runtime ignores what it doesn't know.
- **Newer records are reported.** If a home was last used with a later version, the morning check says so, and the records are read as far as they are understood.

Every record shares a few fields:

| Field | Meaning |
|---|---|
| `id` | `itm_` memory, `prj_` project entry, `out_` outcome, `prm_` promise. Never reused or changed. The same call repeated within an hour gives the same record |
| `created` or `at` | When it was written down |
| `mind` | The model that wrote it |
| `links` | What it has to do with other records: see below |

`links` maps a kind to ids: `derived_from` (it was concluded from these), `supports`, `contradicts` (both stand, and neither is settled) and `belongs_to` (a project's name). They are written once, by the record that names them. What points back is worked out by the index.

`scripts/export.py FILE.zip` writes all of it into one open file, with the original messages behind the quotes, and `--check` verifies one. `README.md` inside lists what stayed out: keys, `private/`, the search index, links, and repositories of their own.

## Daily log

```
# 2026-10-14

**09:12:44** — Operator: did the backup finish?

**09:13:20** — Agent: Yes, at 02:10.

**09:15:00** — body: self sync recovered after 3 failures in a row: committed and pushed
```

Append-only. An entry starts with `**HH:MM:SS** — speaker: text`, and lines without a time belong to the one above. Speakers are `Operator` (you), `Agent`, `body` (the runtime), `Agent (…)` and `drive NAME`. Text that imitates an entry is prefixed with `> `, so nobody can be given words.

## Memory

```json
{
  "id": "itm_2506a6",
  "type": "fact",
  "content": "The harbor office closes at four on Fridays.",
  "keywords": ["harbor"],
  "learned_from": "Operator, Telegram 10-14 13:03",
  "basis": "told",
  "said": {"words": "they close at four on fridays", "at": "2026-10-14T13:03:22"},
  "outside": true,
  "holds_from": "2026-10-01",
  "holds_until": "2027-06-30",
  "check": "has work/harbor.md :: close at four",
  "created": "2026-10-14T13:05:10.120000",
  "supersedes": ["itm_0469ed"],
  "correction": {"kind": "changed", "why": "new hours since October"},
  "links": {"belongs_to": ["the-harbor-book"]},
  "feeling": null,
  "format": 2,
  "mind": "claude-opus-5-6"
}
```

| Field | Meaning |
|---|---|
| `learned_from` | Required. Who or what it came from |
| `basis` | `told`, `observed` or `inferred`. Something you are said to have told, without `said`, is shown as "not in their words" |
| `said` | Your exact sentence, added by the runtime after finding it in your messages |
| `outside` | Came from somewhere a stranger could have written. Never recalled unprompted |
| `holds_from`, `holds_until` | Since when it is true, if that isn't the day it was written, and the last day it is expected to be |
| `check` | How to see that it still holds: see [checks](#checks). `sum` is the checksum for `same` |
| `supersedes` | Memories it corrects. They stay, labeled, and `as_of` searches still find them |
| `correction` | Why. `wrong`: the old one never was true. `changed`: it was, until something happened |
| `reviewed`, `reviewed_before` | When somebody last confirmed it, and how. Earlier times stay |
| `faded`, `faded_at`, `faded_reason` | Let go. Hidden from default search, not deleted |

A correction doesn't touch other files. Memories that were `derived_from` the old one are marked until the agent has looked at each. A second correction of the same memory is refused unless it replaces the first or is marked as contradicting it, and a dispute stays open when only one side is corrected.

Logs, chats and summaries stay as they were written. When a search shows an older entry that says what was corrected later, a line below it says what holds now: `Since then, on 2026-12-20: itm_2506a6 The harbor office closes at four on Fridays.` The match goes by words, so an entry that says the old thing in quite different words is not noticed.

Only you can erase words, with `scripts/erase.py` or on the page. `memory/item-questions/<id>.json` may hold questions the memory answers; they are searched but never shown.

### Checks

| Check | Holds while |
|---|---|
| `exists PATH`, `gone PATH` | The file or folder is there, or isn't |
| `has PATH :: TEXT`, `lacks PATH :: TEXT` | The file contains the text, or doesn't. Case and spacing don't matter |
| `same PATH` | The file is unchanged |
| `newer PATH :: 2d` | The file, or the newest in the folder, is at most that old (`h` for hours) |
| `run tools/checks/x.py` | The agent's own script exits with 0. 1 means the memory no longer holds |

Checks run every morning, all but the scripts also when a memory is shown, and each answer says what was checked. They only read, except what the agent's own script does. A check that can't be made proves nothing. A failed one marks the memory; only a correction changes it.

A check proves only what it looks for. "We don't buy spelt any more" still passes `has list.md :: spelt` if the list says "no more spelt". The morning round takes a minute at most, during which messages wait. What it didn't get to comes first the next day.

## Project

```markdown
# The kiln
Goal: Bowls come out without cracks.
Next: Press the foot of each bowl, then fire eight.
Begun: 2026-12-02 09:55
Last written: 2026-12-20 09:12

## Decided
- 2026-12-02 10:00 [prj_0c41aa]: Fire with wood. [from Operator · by claude-opus-5-6]
- 2026-12-20 09:12 [prj_7be210]: Fire with gas. [from Operator, by mail · settles prj_0c41aa · by claude-opus-5-6]

## Tried, and did not work
- 2026-12-14 18:20 [prj_93d5f0]: Half the speed, 75 degrees an hour: three of eight cracked. [by claude-opus-5-6]
```

Entries are added and never removed. The sections are `Decided`, `Tried, and did not work`, `Open questions` and `Done`. Earlier next steps move to `What was next before`, each with the time until which it stood, and a finished project ends with `Closed`. Your own sections are left alone.

An entry ends an earlier one with `settles`: a decision that is taken back, a question that is answered. What nothing has settled still stands. A session opens with the standing decisions and open questions of each project written in during the last 30 days, however old they are, and the newest failures. If there are too many for the prompt, the oldest are counted instead, and `where_things_stand` shows them all. The dates inside the file count, not the file's own, so a restored home looks the same as before.

Entries you add by hand need only the `- `. One without an id is called by a checksum of its text and its project until something settles it or links to it; then the id is written into its line. A file that isn't UTF-8 is read as well as possible, and never written to.

## Outcome

```json
{"id": "out_5f21c0", "at": "2026-12-14T18:20", "what": "The roof stays dry through the winter.",
 "why": "the beams are new", "sure": 80, "look_on": "2027-03-01",
 "came": "wrong", "happened": "Water came in by the chimney", "settled": "2027-03-01T09:10"}
```

`sure` is a percentage from 50 to 100. `look_on` never changes; if the agent puts the question off, `look_again` has the next day. `came` is `right`, `partly`, `wrong` or `never known`, and missing until then. If the agent changes its verdict or reopens the question, the earlier one stays under `before`.

## Promise

```json
{"id": "prm_41c9e2", "at": "2026-12-14T18:20", "what": "Send the plan to the carpenter.", "to": "Operator", "look_on": "2026-12-18",
 "came": "kept", "happened": "Sent on the 17th", "settled": "2026-12-17T11:02", "format": 2, "mind": "claude-opus-5-6"}
```

`look_on` is the day it is due, if there is one, and never changes: a promise that was put off (`look_again`) is still late. `came` is `kept`, `withdrawn` or `broken`. Until then every session opens with it, whatever the handoff says.

Memories, outcomes and promises that are `derived_from` something which has changed since are marked. `reviewed` takes the mark off: somebody looked, and it still stands.

## Overlooked

```json
[{"id": "ovl_7a11c4", "day": "2026-12-14", "time": "18:21:07", "who": "Agent", "kind": "promise",
  "words": "I'll send the plan to the carpenter by Friday.", "found": "2026-12-15T23:21"}]
```

A session that breaks off can't write down what was settled in it. The background job that sums up a day therefore also names promises, decisions, rules, corrections and failures that stand only in the log. The runtime keeps one only if the words are in that entry, and yours only if you wrote them yourself. It keeps the whole sentence, so that "don't delete the backups" can't come back as "delete the backups". The agent sees it for two weeks, writes the record itself, and answers with `settle`: `recorded` or `not needed`. An answered one never comes back.

## Rules

```markdown
- 2026-10-01: "lengths in meters, never in feet"

## Taken back

- 2026-10-02: "no calls before nine". Taken back 2026-11-05: I get up at six now
```

Only the rules above `Taken back` are put before the agent. The runtime compares the file after every run and writes each rule that came or went into the daily log, so a line that was simply deleted leaves a trace too.

## Voice samples: `identity/voice.md`

```markdown
---
mind: claude-opus-5-6
kept: 2027-01-01
---

> rain on the market, sold 3 cups

Three cups in the rain is still three cups. I hope you got home dry.
```

Up to eight exchanges of small talk, shown to every model except the one named in `mind`. Without that line, every model sees them. The outgoing model picks them from two dozen candidates when a model takes over that has never run here, or not for 30 days. If it can't be reached, a rule picks, but only when the file doesn't exist yet. You and the agent can edit it.

## Letters: `identity/letters/`

`<date and time>-<model>.md`, written by the outgoing model for the next one.

```markdown
---
from: claude-opus-5-6
to: claude-haiku-5-5
written: 2027-01-01
---

Take up the thing itself first, and don't explain the joke. …
```

The newest is shown at session start for a week to any model but its author. After that, search finds it.

## Skill

```markdown
---
name: weekly-report
description: "Writes the harbor's weekly report. Open it when the report is due or somebody asks for the harbor's figures."
metadata:
  done: "2026-12-07, at the third try"
  made: "2026-12-07"
---

1. `python fetch.py --iso-week 2026-50`, in this folder. …
```

The open [agentskills.io](https://agentskills.io/specification) format. The model sees only `description` until it opens the skill. `done` says when the work happened; drafts have `seen` instead, with the dates found in the records. An optional `trial.json` holds [test cases](SKILLS.md#test-one).

Drafts are in `tools/skill-drafts/`, retired skills in `tools/skills-aside/`.

## Scheduled task

`config/drives.json` in the runtime, or `drives.json` in the home.

```json
{"name": "reading", "at": "14:00", "window_min": 90, "days": [0, 2, 4], "effort": "high",
 "prompt": "Read one paper from the list and write down what it changes."}
```

| Key | Meaning |
|---|---|
| `at`, `window_min` | Start time, and how late it may still run. After that it is reported as missed |
| `days`, `dom` | Weekdays (Monday is 0), or a day of the month |
| `kind` | `self` (the agent, default), `housekeeping` with a `task`, or `script` with a `script` |
| `if` | A script in the home that decides whether to run: exit 0 runs the task with its output in the prompt, 1 skips, anything else runs it and reports a broken check |
| `rotate_after` | Closes the session afterwards |
| `part` | Ties the task to a prompt aid's switch |

`script` tasks run without the guard, so they only work from `config/drives.json` or for files in the runtime's own `scripts/`. An `if` check runs for at most a minute, without the runtime's keys.

## Wake-up: `state/wakeups.json`

```json
{"id": "141502", "at": "2026-10-14T16:00", "note": "see whether the long run has finished", "every_min": 30}
```

Set by the agent with its own tools. `on` waits for an event instead (a process ends, a file appears), with `at` as the latest time. `if` works as above.

## Proposal

`proposals/runtime/<id>.md` holds a title, the reason and the change. A folder of the same name holds complete replacement files at their runtime paths, and `<id>.diff` shows the difference. Answer `ok <id>`, `no <id>` or `later <id>`.

Approvals count in `state/approvals.json`, not in the proposal, which the agent could edit:

| Key | Meaning |
|---|---|
| `told`, `told_in` | Checksum of the files you were shown, and the message that showed them |
| `approved`, `at` | Checksum you approved, and when. Cleared once used or withdrawn |
| `asked` | Checksum you were asked about because the proposal claimed approval |

## Records kept by the runtime

| Path | Contents |
|---|---|
| `memory/sessions/YYYY-MM-DD.md` | What the agent wrote and which tools it used in each run. Up to 2,000 characters of speech and 4,000 of thinking per entry |
| `memory/daily-summaries/`, `weekly-…`, `monthly-…` | Written by a background job |
| `memory/exams/` | [Exam](EXAM.md) results for the agent |
| `memory/imported/<name>/` | Notes and chats from other assistants, searchable but marked as imported |
| `memory/auto-memory/` | A copy of the model program's own memory |
| `state/body.db` | Every message in full, runs and usage |
| `state/exams/` | The latest exam with every answer, and how the agent's own mistakes and the core questions did over time |
| `state/side/` | [Side jobs and second looks](SIDE-WORK.md), running and ended |
| `state/checks.json` | When each memory's check last held |
| `state/records.json`, `state/sealed.json` | Progress of the morning check, and which session files are in which backup |
| `index/` | The search index. Safe to delete |

`state/` isn't in the home's git repository, but it is in the encrypted backups, and its messages and runs are in the export. Three things exist only there: the rest of messages over 6,000 characters, the originals that quotes are checked against, and the chat as the page shows it.
