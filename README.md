# runtime-demo

The runtime for a persistent autonomous agent. It keeps one agent running day after day on your own computer: it receives messages, runs scheduled work, keeps long-term memory, and recovers by itself after a crash or reboot. It runs on Windows, Linux and macOS.

You talk to it where you already are: Telegram, Discord, Slack, Matrix, Signal, e-mail, or a page on your own computer. All of them are one conversation ([docs/CHANNELS.md](docs/CHANNELS.md)).

The model behind the agent can be changed. The runtime drives the command-line program of a coding agent (Claude Code, Google's Antigravity CLI and others), and everything it knows about such a program is in one file. It can also do without one, and talk to a model's API or to a model on your own computer. Whatever the runtime adds to help a model along can be switched off for a model that no longer needs it, and a trial says which that is ([docs/PARTS.md](docs/PARTS.md)). Before you change the model, an exam made from the agent's own memories, rules and skills shows what the new one would lose of them ([docs/EXAM.md](docs/EXAM.md)).

What the agent remembers, what it has promised and the rules it was given are files, and they stay when the model changes. How it sounds comes partly from the model. As far as it has been seen here, most of that stays within one maker's family of models, though a much smaller one can be told apart; from another maker's, expect another voice. So the model that goes picks examples of how the agent talks and leaves a letter for the next one, and the exam shows how much has changed.

It comes from a private, working system built on Anthropic's Claude Code, and has since been carried over to other programs, Google's Gemini among them. That design has run one agent almost every day since September 2026, on five Claude models in turn, and a second one on Gemini since November 2026. About a third of the code here runs in the first of them, most of the core among it. The setup, the page, the direct way to a model's API, the backup, the skills and the exam are newer: they have tests and short runs behind them, and no long one. Designed and operated by Clayton Schnell; implemented with AI coding tools under his design and review. The agent's own files (identity, memory, correspondence) live in a separate private repository and are not part of this one.

About 24,000 lines of Python in 103 files, and 532 unit tests.

## Setting it up

Read [SECURITY.md](SECURITY.md) first. In short: the agent can do whatever your user account can do. Give it an account of its own, or a machine.

You need Python 3.12 or newer and git (on Windows, Git for Windows). Then, in this folder:

```
setup.cmd          Windows (in PowerShell: .\setup.cmd)
sh setup.sh        Linux and macOS
```

It asks some ten questions, one at a time: which program or model is to run the mind, where the agent's folder should be, what the two of you are called, where you want to talk, and into which folder a locked copy of everything goes each night. It finds out what is there already, and offers to install the program you chose and to start its sign-in. Nothing is installed, signed in to or started without a yes to that very thing. What few people want to change is taken as usual and named at the end; `--all` asks about that as well. At the end it can try the engine for real, have the system start the agent whenever you sign in, and open its page in your browser.

There the agent writes first: who it is, and what it would like to know of you. Tell it what you want off your hands and when it is not to write to you. The page also shows its plan, its memory, what it has learnt to do and how it is, and has the settings that you may want to change. For your phone, run the setup again and add Telegram or another channel.

To see the runtime move with no account and no model at all:

```
setup.cmd --auto --set understood=yes --set engine=stub          (or: sh setup.sh …)
```

It prints how to start it and the passphrase for its page.

Afterwards, `python` standing for `.venv\Scripts\python.exe` or `.venv/bin/python`:

| | |
|---|---|
| `python scripts/configure.py` | what is set, and what is missing |
| `python scripts/check_engine.py` | tries the engine for real, in a throwaway home |
| `python scripts/start.py` | runs the agent in this window |
| `python scripts/autostart.py on` (`off`, `remove`) | lets the system start it, and look after it |
| `python scripts/status.py` | how it is |
| `python scripts/talk.py` | a talk with it in a terminal |
| `python scripts/trial.py` | what the runtime tells the model at each start, what that costs, and whether this model needs it |
| `python scripts/exam.py` | whether the agent is still itself with another model: both sit an exam made from its own files |
| `python scripts/backup.py` | everything in one locked file, the full session records beside it, and back again with `--restore` |
| `python scripts/update.py` | what is new; `--yes` takes it, after a test apart from the running copy |
| `python scripts/import_memory.py` | brings in what another assistant knows of you: an export from ChatGPT or Claude, a folder of notes |
| `python scripts/erase.py "words"` | takes words out of everything that is kept here, the history of the files included |

Who the agent is stands in `AGENTS.md` in its own folder. The setup writes a short one to begin with; the rest is up to you.

## Engines

| `AGENT_ENGINE` | Runs on | State |
|---|---|---|
| `claude_code` | Claude Code | The original; passes the live check |
| `agy` | Google's Antigravity CLI (Gemini) | Passes the live check |
| `direct` | A model's API, or a model on this computer (Ollama, LM Studio, llama.cpp), with no program between. Shells, files, web pages, pictures, skills, tool servers, a read-only helper | Tested against a stand-in server, **not yet with a real model** |
| `codex` | OpenAI's Codex CLI | Written from its documentation, **never run** |
| `grok` | xAI's Grok Build | Written from its documentation and source, **never run** |
| `copilot` | GitHub's Copilot CLI | Written from its documentation, **never run** |
| `qwen` | Alibaba's Qwen Code | Written from its documentation and source, **never run** |
| `stub` | nothing | Replies by rule, to see the runtime move without an account |

The live check (`scripts/check_engine.py`) runs the real program in a throwaway home and tests what the runtime relies on: that sessions resume, that the guard is asked and obeyed, that the orientation arrives whole, that the tools answer. It tests the plumbing with short questions. It does not show how well a model does the agent's work, and the `agy` engine as written here has not yet run an agent for days on end. [docs/ENGINES.md](docs/ENGINES.md) says what an engine must do, how to add one, and why some programs are not on the list.

## Vocabulary

The code uses its own terms throughout, and refers to the two parties as `Agent` and `Operator`. The terms map onto ordinary ones:

| In the code | Meaning |
|---|---|
| body | this runtime: the long-running process and everything it supervises |
| self tree / home | the agent's working directory: its memory, notes and projects (`AGENT_HOME`) |
| engine | the file that knows one command-line program (`body/engines/`) |
| breath | one invocation of the model inside the day's session |
| drive | a scheduled task, defined in `config/drives.json` |
| mind | the model a breath runs on (primary or fallback) |
| housekeeping | clerical jobs run in throwaway sessions that are not the agent |
| proposal | a change the agent requests and the operator approves |
| pilot light | the watchdog |

## What is in here

| Path | What it does |
|---|---|
| `body/main.py` | Main loop: what the channels hear, due drives, one breath at a time |
| `body/session.py` | The session's story: one per day, resumed for every breath; when it closes, and why |
| `body/engines/` | One file per command-line program: how to run a turn, how it words its errors, what it can't do |
| `body/midbreath.py` | Hands a message to a breath that is already running, where the program can take one |
| `body/outage.py`, `owed.py`, `outbox.py`, `store.py` | What was due stays due: outages, failed breaths, unsent replies, files in use |
| `body/paths.py` | Where the folders are, and every setting: environment, then `.env`, then the default |
| `body/direct/` | The loop, the tools and the providers for when there is no program: about a thousand lines |
| `body/machine.py`, `procs.py`, `service.py` | All that differs between Windows, Linux and macOS: shells, processes, starting by itself |
| `body/scheduler.py` | Scheduled drives, plus wake-ups the agent sets for itself (at a time, or when a process exits or a file appears) |
| `body/channels/` | One file per service where the two of you write to each other, and the page |
| `body/voice.py`, `transcribe.py` | Text-to-speech out, local speech-to-text in |
| `body/boot.py`, `parts.py` | The short orientation that opens each session, measured at call time, and which parts of it a model gets |
| `body/skills.py`, `habits.py` | What the agent has learnt to do, and the month of work in brief from which a clerk drafts more |
| `body/settings.py`, `overview.py` | What can be set while it runs, and how it is, for the page |
| `body/backup.py` | The locked copy of everything |
| `body/records.py` | Each morning: what is not on record, whether there is a second copy, and what the night could not do |
| `body/orders.py` | `/stop`, `/pause`, `/go` and `/status`, and the limit for a day |
| `body/proposals.py`, `approvals.py`, `apply.py`, `workshop.py` | Change control (below) |
| `body/secrets.py` | Keeps credentials out of commits and pushes: looks through what is staged, and through every commit that is about to leave |
| `body/sync.py` | Commits and pushes the agent's files after every breath; clears stale locks; leaves oversized files out |
| `body/shell.py`, `removal.py`, `protect.py` | Reads Bash, PowerShell and cmd commands well enough to judge what they would do |
| `hooks/wire.py` | Turns each program's form of a tool call into one, and the answer back |
| `hooks/guard.py` | Pre-execution safety hook built on the two files above |
| `hooks/housekeeping_guard.py` | Confines clerical sessions: no shell, reads only in the home, writes only to their output folders |
| `memory_mcp/server.py` | MCP tool server: memory search, scheduling, messaging, status, proposals |
| `memory_mcp/index.py`, `embed.py`, `dense_*.py` | Memory index: SQLite FTS5 fused with dense vectors, rebuilt nightly from files |
| `scripts/setup.py` | Sets all of this up, by asking |
| `scripts/start.py` | Supervisor: restarts on crash with capped backoff |
| `scripts/pilot_light.py` | Watchdog, started by the system every five minutes: restarts a dead or hung process |
| `scripts/configure.py`, `check_engine.py` | Says what a machine still needs; tries an engine for real |
| `scripts/trial.py`, `config/trials.json` | Tries a model with and without what the runtime adds |
| `scripts/exam.py`, `body/exam.py` | Holds another model against the present one, on questions from the agent's own files |
| `body/manner.py` | The last breath of a mind that goes: examples of how the agent talks and a letter, for the next one to open with |
| `tests/` | 532 unit tests that need no model and no network; `benchmark_recall.py`, which needs both search models and two public sets of questions |

## Design points

**The agent is its files.** Identity, memory and handoff are plain files in one folder, in formats described in [docs/FORMATS.md](docs/FORMATS.md). Changing the engine closes the open session and opens the next from the same files. That the files survive doesn't mean that the next model lives by them, so there is an exam for it, and the one that goes leaves a letter.

**What a program can't do is written down, and made up for.** One can't take a message while it works, so the message waits and the sender is told. One doesn't say when it has compacted its context, so that is inferred from the context's size.

**One resumed session per day.** An earlier runtime started a fresh process for every invocation, 35 to 79 times a day, each reloading 25,000 to 35,000 tokens of context. This one holds a single session per day and resumes it, so context carries across the day at cached cost.

**Files are the memory; the index is disposable.** Memory is plain files under git. The search index is derived from them, rebuilt nightly, and can be deleted at any time. Search is lexical (BM25) fused with dense retrieval by reciprocal rank; then a small model reads the best sixty together with the question and puts them in order. Without the models it falls back to words alone, and says so.

**Memories come without being asked for.** An agent searches when a word reminds it of something, and gives plain wrong advice when none does. So each message brings along the few memories that share its rare words, and a new session begins with the reminder to look before advising. Six everyday requests were tried with a strong model, each of them going wrong unless it thinks of what it knows about you: 5 of 12 runs were right without these two, 24 of 24 with them in a small memory, and 28 of 36 in one of a thousand entries ([docs/PARTS.md](docs/PARTS.md)).

**A memory says what it rests on.** Who or what it came from is required. When it rests on something the operator wrote, their own words are looked up in the messages that arrived and kept with it, the whole sentence; words that they never wrote are refused. What came from a stranger's page or mail carries that mark wherever it shows up. A correction replaces and never deletes, except when the operator has words erased for good.

**A loss is noticed while something can be done about it.** No program can promise that nothing is ever lost, and one that is on a single disk least of all. So what comes in is on the disk before it counts as heard, and a file is replaced whole. The setup asks for a folder, and a locked copy of everything goes there each night, read back before it counts. The programs delete their full session records after a while (Claude Code after thirty days); each of them is sealed into that folder once, and stays. A day whose night was missed gets its record later. And each morning every message is looked up in the log, every day in the session records, and the memory is held against what its repository had the day before: what is missing is told once, with the way to get it back, and nothing is put back unasked.

**What took three tries is not worked out again.** The last breath of a day is asked what could be easier next time, and once a week a clerk reads a month of work in brief and drafts what came back in it. The times that a draft names are looked up in the records before the agent sees it. Skills are counted when they are opened, changed where they were wrong, and can be tried with and without ([docs/SKILLS.md](docs/SKILLS.md)).

**What the model is told is on trial, what keeps it in bounds is not.** Reminders, overviews and summaries have names, reasons and switches, for all models or for one. Permissions, keys, limits, the record and everything that outlives a crash have none.

**The agent proposes changes to its runtime; it does not make them.** The guard refuses writes into this tree. To change it, the agent edits its own clone, runs the tests there, and submits a proposal with the changed files and the test result. The operator is told every file by name, and answers `ok`, `no` or `later` with the proposal's id. On `ok`, the runtime copies in exactly those files, runs the tests, commits them, and restarts; on failure, or after a crash in between, it restores the originals. The yes holds for one attempt, and for nothing that was changed after it was asked for.

**Commands are read, not pattern-matched.** The guard parses shell commands into statements and resolved paths, including commands nested inside `bash -c`, `powershell -Command` and `cmd /c`, and judges deletes and kills by their actual targets. It refuses what it can't read. It is a seatbelt, not a wall: it catches mistakes, and a script that is written to a file and then run goes past it. So the runtime also compares itself with what was committed, before every breath, and tells the operator of any difference.

**One word stops it.** `/stop` from any chat ends what the agent is doing and everything it started for it, and holds whatever would start by itself until `/go`. The runtime sees to that without asking the model. A limit for the day's tokens does the same by itself.

**Nothing waits on a human.** Git runs with prompts disabled and a timeout that ends the whole process tree. A supervisor, a lock file, a heartbeat and a separate watchdog cover crash, hang and reboot.

More detail is in [DESIGN.md](DESIGN.md). The habits that turned out to matter as much as the code are in [docs/PRACTICES.md](docs/PRACTICES.md).

## Running the tests

```
python tests/run.py
```

About a minute; `-j 8` makes it use more of the computer. It sees nothing of a real agent: each worker gets a throwaway home and no settings, and can't start a real program. The suite passes on Windows 11, on Ubuntu 24.04 and, on GitHub's machines, on macOS. **On a Mac only these tests have been run so far, no whole agent**: what is different there, such as starting by itself, is written from Apple's documentation.

## Searching memory by meaning

Without anything more, memory is searched by words. The setup offers to add search by meaning, which takes 1 to 5 GB more (PyTorch) and wants a graphics card; on a processor alone it works, slowly. The setup fetches the two models it uses, at the exact versions that were measured (about 2.4 GB); nothing is fetched afterwards. On Windows, the usual PyTorch has no support for graphics cards. For an NVIDIA card, put in the build that has it, by hand:

```
.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu130
```

## Status

Not released yet. What has been run for real, and what has only been tested against stand-ins, is said at each engine and each channel above and in [docs/CHANNELS.md](docs/CHANNELS.md).

If you miss something, such as a channel that isn't there, ask for it in an issue. Pull requests are welcome too; [CONTRIBUTING.md](CONTRIBUTING.md) says what makes one easy to take.

If you are trying it for somebody else, [docs/TRYING.md](docs/TRYING.md) says what to look at and what to tell of.

## Licence

Copyright 2026 Clayton Schnell. [Apache License 2.0](LICENSE): you may use it, change it and pass it on, and there is no warranty. The libraries and models that the setup fetches have licences of their own.
