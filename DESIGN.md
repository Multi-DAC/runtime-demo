# Design

A condensed version of the planning document the runtime was built from in September 2026, brought up to date in December. Terms are defined in the README.

## Why this runtime exists

The previous runtime worked, but every invocation was a fresh process that paid 25,000 to 35,000 tokens of boot context again. Much of that context was instrumentation describing the runtime itself. Measured over its last three weeks: 35 to 79 session starts a day against about 12 scheduled tasks.

## Principles

1. **Agent files and runtime are separate trees.** The home directory holds identity, memory and work. This repository holds code and configuration only. Nothing that runs lives in the home; nothing about the agent lives here.
2. **The runtime does not edit itself.** The agent changes its own files freely. Changes to the runtime are proposed and applied only after the operator approves. This one structural cut ended the repair loop.
3. **One session, resumed.** A day is one session of the program that runs the mind. Every message and every scheduled task resumes it. A nightly handoff closes it and the morning opens the next.
4. **The boot is thin and measured.** A short orientation generated at call time: date, last handoff, a one-line-per-day timeline. No instrumentation in the prompt. Health goes to a log the agent can query.
5. **Nothing self-authored is pushed at start.** Lessons live in memory and are retrieved when relevant. The boot file is never edited to record an error.
6. **If it can be a script, it is a script.** Reindexing, backup, log rotation and timeline generation are code. Work that needs judgment but not the agent runs in a throwaway session with a tight brief and its own, stricter guard.
7. **Explicit configuration.** Settings, hooks and MCP servers are written by the runtime from one place and compared before every invocation, so neither a change in a program's defaults nor an edit in the home can silently alter behaviour.
8. **The model is a part, not the foundation.** What depends on one program lives in one file. The rest of the code asks for it by name.
9. **Help for the model is temporary.** General methods that grow with the model have always overtaken what people built around its weaknesses, and a reminder that helped one model can hold back the next. So there are two kinds of structure here. What holds whichever model is there (who may order what, keys, limits, state, the record) is fixed. What makes up for a model is in `body/parts.py`, each piece with its reason, and can be switched off for a model by name. `scripts/trial.py` measures whether it is still needed. New help goes there or nowhere. The opposite question, whether another model still acts on what this agent knows, is asked by `scripts/exam.py` ([docs/EXAM.md](docs/EXAM.md)): in a copy of the home, against the old model's own second try and not against perfection.
10. **Push only what nobody would think to look up.** What the agent can find by itself is left for it to find. What is put before it is what it can't know that it is missing: the rules it was given, what happened since the handoff, and with each message the few memories that share rare words with it.
11. **Irreplaceable data is on two disks.** The home directory is a git repository, committed and pushed after every invocation and again nightly, by scripts. The runtime's own repository is never committed by the clock: only a proposal that was approved is.

## Session model

- The process holds one session id for the current day. Inbound messages and scheduled prompts are serialised through it, one invocation at a time.
- The session's working directory is the home directory.
- The runtime puts the orientation into a session's first prompt itself. Hooks are not reliable for that: Claude Code passes on 10,000 characters of a hook's text and shows only a preview of anything longer.
- Compaction is the program's own. Where a hook tells of it, the daily log notes it; where none does, it is inferred from the context growing much smaller, and the next prompt carries the short orientation.
- A session may be closed early, after a handoff, once it holds a set number of tokens or has been compacted a set number of times. The default depends on the engine.
- When breaths keep failing in the same words, the session itself is suspected: the next one gets a new session. A usage limit, an outage or a time limit never counts towards this.
- The operator outranks the schedule but never interrupts an invocation. A message arriving mid-task is handed to the running invocation between two of its steps, where the program allows it. It counts as answered only if something was sent back after it was read. Where the program does not allow it, the operator gets one automatic "busy" line and is answered before the next task starts.
- A usage cap retries on the fallback model. If that is capped too, scheduled tasks wait and retry inside their window; messages are always read and queued.
- An outage (network, sign-in, the provider, the program itself) is told from a failure and costs nothing that was due. A failure is tried three times and then reported.
- Rotation and restart are flags written by the agent's tools and honoured only between invocations.

## Memory

- Canonical memory is files. The index is derived and disposable.
- The index is SQLite FTS5 over daily logs (chunked by timestamp), message history, memory items, session digests and written work.
- Retrieval fuses a lexical ranking with a dense one by reciprocal rank. The dense half runs in its own worker process, so the tool server never loads the numerical libraries; if the worker is down, search stays lexical.
- The best sixty of both go to a small reranking model, each with its day and the end of what was said before it, and its order stands. On LoCoMo this raised the evidence found in the first five from 55 to 74 of 100, more than any change to the fusion. A question may bring other wordings of itself, which are fused with it.
- An agent looks something up when a word reminds it of something. For "where do I put the family photos?" nothing does, and a decision of last spring is passed over. So up to three memories come with each message, found by rare shared words in some milliseconds and without a model (`memory_mcp/unasked.py`). Each comes once in a session, marked as a guess; never one that was corrected or came from outside.
- What was written since the last build is embedded at the next search, so that a day can be found by meaning before its night.
- An item is opened whole with what stood around it. Provenance acts where it matters: a quote is checked against the inbox when it is written, and the mark of an outside source is shown wherever the item is.
- Memory items can supersede earlier ones. Superseded items are labelled, never hidden, and an `as_of` search ignores links made after the date asked about.
- When an item is superseded, the nearest others are shown to whoever corrects it, since they may rest on the same mistake.
- Each night the day's transcripts are distilled into a digest, the index is rebuilt in one pass, and a prose summary is written. Weekly and monthly summaries roll those up. Days that were missed are made up for, a digest that was written before its day was over gets the rest, and one that holds more than is left of its transcripts is left alone.
- Each morning the records are looked through for what is missing (`body/records.py`): messages against the daily log, days against the session digests, memory files against the last commit that was seen, full transcripts against the locked copies. What was missed because the computer is off at night is done then. Each finding is told once.
- A recall battery (`scripts/recall_battery.py`) scores the index against known questions, so changes to retrieval are judged by measurement.

## Change control

1. The agent works in its own clone of the runtime and runs the tests there.
2. It submits a proposal: a description, the changed files at their runtime paths, the diff, and the test result.
3. The runtime tells the operator what the proposal is and names every file it carries, and keeps a checksum of them.
4. The operator replies `ok`, `no` or `later` with the proposal's id, by message. The runtime settles the proposal without invoking the model. An `ok` counts only if the files are still the ones the operator was told of, if it came after that message, and only for one attempt. A sentence can take a yes back but never give one. The status in the proposal itself counts for nothing, since the agent could write it.
5. On `ok` (with the id; without one it counts only while a single proposal waits), the runtime backs up the originals, copies the files in, runs the tests, commits those files alone with the approval recorded, pushes, and restarts if code or configuration changed.
6. On any failure it restores the originals and marks the proposal failed. The originals wait in the state folder until the change is committed: if the body dies during the tests, the supervisor puts them back before it starts the body again, and needs none of the body's code for it.

A proposal that touches the guard, the approvals, the engines or the tests says so in the message. The environment file, the state directory, the virtual environment and the git directory are off limits to proposals.

## Safety

- One PreToolUse hook blocks: writes into the runtime tree; killing the runtime, its supervisor, an invocation or the tool server; recursive deletes that would reach protected directories; disabling the scheduled tasks; changing the environment that every program of the user starts with; opening the file with the keys; force-push; and a short list of machine-level commands.
- It refuses the tool servers that are not the body's own, whether they come from the user's settings or their account, until the operator lets them in by name.
- It also refuses writes to the boot file, to the settings that tell a program the hook exists, and to what the system runs by itself. It refuses any call it cannot read, and any it has not finished reading after ten seconds.
- The hook reads commands instead of matching patterns: it splits Bash, PowerShell and cmd into statements, follows `cd`, expands known variables, opens nested command strings, and resolves junctions before judging a path. Where a `cd` may not have happened, what comes after is judged in both folders.
- The hook is not a wall, since a script that the agent writes and runs can do all that the user can. So the runtime is compared with what was committed at the start and before every invocation, and the operator is told of a difference (the installed packages excepted). [SECURITY.md](SECURITY.md) has the whole of it.
- The body's own keys are in a file outside both trees. Nothing the body runs is given them: no program, git, test or script.
- Clerical sessions have a separate guard: no shell at all, reads only in the home, and writes only into their output folders.
- A credential gate runs between `git add` and `git commit` on both automatic commit paths. It unstages a file whose purpose is to hold a credential, or that holds one of the body's keys and can't be cleaned, takes out of the committed copy what can only be one, and reports what looks like one. If it can't run, there is no commit. Most of what looks like a credential in an agent's notes is not one, and a gate that dropped every such file would lose the agent's memory.
- Before each push the same look goes through every commit that the remote doesn't have yet, since the agent commits too. The runtime names the commit, the remote and the branch itself, so that what was looked at is what is pushed. It goes where a plain `git push` would, or nowhere; only a new branch is published under its own name without being asked, since a home's first push is one.
- A size gate leaves oversized files out of commits, so one large download cannot block every later push.

## Resilience

- A lock file holds the process id; a second instance exits immediately. If the last one died in the middle of an invocation, the program it left running is ended first, so that two never share a session.
- The supervisor restarts on crash with a capped, backed-off loop and stops on a clean exit.
- The watchdog is started by the system every five minutes (a scheduled task, a systemd timer or a launchd agent) and imports nothing from the runtime. It starts the process if it is dead, and kills and restarts it if the heartbeat is more than 15 minutes old. The heartbeat goes on during an invocation of any length, and stops when the main loop hangs between invocations.
- A mistake in the agent's own `drives.json` costs the one entry it is in, or that file's drives when it can't be read at all. The body's own go on, and the daily log says what is left out and why.
- After pushes that failed, the next ones wait longer and longer, so that one that can't get through does not hold up every invocation.
- The system starts everything again when the user signs in. On Linux, `loginctl enable-linger` does it without a sign-in.

## Three systems

The runtime was built on Windows. What differs elsewhere is in three files: `body/machine.py` (shells, folders, rights), `body/procs.py` (processes) and `body/service.py` (starting by itself). The guard knows two kinds of shell and the paths of each system. Tests for one system only say so and are skipped elsewhere; all others run on each.
