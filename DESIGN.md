# Design

A condensed version of the planning document the runtime was built from in September 2026. Terms are defined in the README.

## Why this runtime exists

The previous runtime worked, but every invocation was a fresh process that paid 25,000 to 35,000 tokens of boot context again. Much of that context was instrumentation describing the runtime itself. Measured over its last three weeks: 35 to 79 session starts a day against about 12 scheduled tasks.

## Principles

1. **Agent files and runtime are separate trees.** The home directory holds identity, memory and work. This repository holds code and configuration only. Nothing that runs lives in the home; nothing about the agent lives here.
2. **The runtime does not edit itself.** The agent changes its own files freely. Changes to the runtime are proposed and applied only after the operator approves. This one structural cut ended the repair loop.
3. **One session, resumed.** A day is one Claude Code session. Every message and every scheduled task resumes it. A nightly handoff closes it and the morning opens the next.
4. **The boot is thin and measured.** A short orientation generated at call time: date, last handoff, a one-line-per-day timeline. No instrumentation in the prompt. Health goes to a log the agent can query.
5. **Nothing self-authored is pushed at start.** Lessons live in memory and are retrieved when relevant. The boot file is never edited to record an error.
6. **If it can be a script, it is a script.** Reindexing, backup, log rotation and timeline generation are code. Work that needs judgment but not the agent runs in a throwaway session with a tight brief and its own, stricter guard.
7. **Explicit configuration.** Settings, MCP servers and the system prompt are passed as flags, so a change in CLI defaults cannot silently alter behaviour.
8. **Irreplaceable data is on two disks.** The home directory is a git repository, committed and pushed after every invocation and again nightly, by scripts.

## Session model

- The process holds one session id for the current day. Inbound messages and scheduled prompts are serialised through it, one invocation at a time.
- The session's working directory is the home directory.
- Compaction is Claude Code's own. A PreCompact hook notes it in the daily log.
- The operator outranks the schedule but never interrupts an invocation. A message arriving mid-task gets one automatic "busy" line and is answered before the next task starts.
- A usage cap retries on the fallback model. If that is capped too, scheduled tasks wait and retry inside their window; messages are always read and queued.
- Rotation and restart are flags written by the agent's tools and honoured only between invocations.

## Memory

- Canonical memory is files. The index is derived and disposable.
- The index is SQLite FTS5 over daily logs (chunked by timestamp), message history, memory items, session digests and written work.
- Retrieval fuses a lexical ranking with a dense one by reciprocal rank. The dense half runs in its own worker process, so the tool server never loads the numerical libraries; if the worker is down, search stays lexical.
- Memory items can supersede earlier ones. Superseded items are labelled, never hidden, and an `as_of` search ignores links made after the date asked about.
- Each night the day's transcripts are distilled into a digest, the index is rebuilt in one pass, and a prose summary is written. Weekly and monthly summaries roll those up.
- A recall battery (`scripts/recall_battery.py`) scores the index against known questions, so changes to retrieval are judged by measurement.

## Change control

1. The agent works in its own clone of the runtime and runs the tests there.
2. It submits a proposal: a description, the changed files at their runtime paths, the diff, and the test result.
3. The operator replies `ok`, `no` or `later`, by message. The runtime settles the proposal without invoking the model.
4. On `ok`, the runtime backs up the originals, copies the files in, runs the tests, commits with the approval recorded, pushes, and restarts if code or configuration changed.
5. On any failure it restores the originals and marks the proposal failed.

The environment file, the state directory, the virtual environment and the git directory are off limits to proposals.

## Safety

- One PreToolUse hook blocks: writes into the runtime tree; killing the runtime, its supervisor, an invocation or the tool server; recursive deletes that would reach protected directories; disabling the scheduled tasks; force-push; and a short list of machine-level commands.
- The hook reads commands instead of matching patterns: it splits Bash, PowerShell and cmd into statements, follows `cd`, expands known variables, opens nested command strings, and resolves junctions before judging a path.
- Clerical sessions have a separate guard: no shell at all, and writes only into their output folders.
- A credential gate runs between `git add` and `git commit` on both automatic commit paths. It unstages anything that carries a credential, by file name or by content.
- A size gate leaves oversized files out of commits, so one large download cannot block every later push.

## Resilience

- A lock file holds the process id; a second instance exits immediately.
- The supervisor restarts on crash with a capped, backed-off loop and stops on a clean exit.
- The watchdog runs every five minutes from its own scheduled task and imports nothing from the runtime. It starts the process if it is dead, and kills and restarts it if the heartbeat is more than 15 minutes old.
- A logon task brings everything back after a reboot.
