# runtime-demo

The runtime for a persistent autonomous research agent built on Anthropic's Claude (Claude Code and the Model Context Protocol). It keeps one agent running day after day on a Windows 11 machine: it receives messages, runs scheduled work, keeps long-term memory, and recovers by itself after a crash or reboot.

This is a snapshot of a private, working system, published for reference. Designed and operated by Clayton Schnell; implemented with AI coding tools under his design and review. The agent's own files (identity, memory, correspondence) live in a separate private repository and are not part of this one.

About 10,000 lines of Python in 47 files, six PowerShell service scripts, and 85 unit tests.

## Vocabulary

The code uses its own terms throughout, and refers to the two parties as `Agent` and `Operator`. The terms map onto ordinary ones:

| In the code | Meaning |
|---|---|
| body | this runtime: the long-running process and everything it supervises |
| self tree / home | the agent's working directory: its memory, notes and projects (`AGENT_HOME`) |
| breath | one invocation of the model inside the day's session |
| drive | a scheduled task, defined in `config/drives.json` |
| mind | the model a breath runs on (primary or fallback) |
| housekeeping | clerical jobs run in throwaway sessions that are not the agent |
| proposal | a change the agent requests and the operator approves |
| pilot light | the watchdog |

## What is in here

| Path | What it does |
|---|---|
| `body/main.py` | Main loop: Telegram poller thread, inbox, due drives, one breath at a time |
| `body/session.py` | Drives the Claude Code CLI: one session per day, resumed for every breath; fallback model on a usage cap |
| `body/scheduler.py` | Scheduled drives, plus wake-ups the agent sets for itself (at a time, or when a process exits or a file appears) |
| `body/telegram.py`, `voice.py`, `transcribe.py` | Messaging: long-poll in, text out, text-to-speech out, local speech-to-text in |
| `body/boot.py` | Composes the short orientation that opens each session, measured at call time |
| `body/proposals.py`, `apply.py`, `workshop.py` | Change control (below) |
| `body/secrets.py` | Refuses to commit a credential: scans what is staged between `git add` and `git commit` |
| `body/sync.py` | Commits and pushes the agent's files after every breath; clears stale locks; leaves oversized files out |
| `body/shell.py`, `protect.py` | Reads Bash, PowerShell and cmd commands well enough to judge what they would do |
| `hooks/guard.py` | Pre-execution safety hook built on the two files above |
| `hooks/housekeeping_guard.py` | Confines clerical sessions: no shell, writes only to their output folders |
| `memory_mcp/server.py` | MCP tool server: memory search, scheduling, messaging, status, proposals |
| `memory_mcp/index.py`, `embed.py`, `dense_*.py` | Memory index: SQLite FTS5 fused with dense vectors, rebuilt nightly from files |
| `scripts/start.ps1` | Supervisor: restarts on crash with capped backoff |
| `scripts/pilot_light.ps1` | Watchdog on its own scheduled task: restarts a dead or hung process |
| `tests/test_body.py` | 85 unit tests that need no model and no network |

## Design points

**One resumed session per day.** An earlier runtime started a fresh process for every invocation, 35 to 79 times a day, each reloading 25,000 to 35,000 tokens of context. This one holds a single session per day and resumes it, so context carries across the day at cached cost.

**Files are the memory; the index is disposable.** Memory is plain files under git. The search index is derived from them, rebuilt nightly, and can be deleted at any time. Search is lexical (BM25) fused with dense retrieval by reciprocal rank, and falls back to lexical alone if the vectors are unavailable.

**The agent cannot modify its own runtime.** The safety hook blocks writes into this tree. To change it, the agent edits its own clone, runs the tests there, and submits a proposal with the changed files and the test result. The operator answers yes or no. On yes, the runtime copies the files in, runs the tests, commits, and restarts; on failure it restores the originals.

**Commands are read, not pattern-matched.** The safety hook parses shell commands into statements and resolved paths, including commands nested inside `bash -c`, `powershell -Command` and `cmd /c`, and judges deletes and kills by their actual targets. It is described in the code as a seatbelt, not a wall.

**Nothing waits on a human.** Git runs with prompts disabled and a timeout that ends the whole process tree. A supervisor, a lock file, a heartbeat and a separate watchdog cover crash, hang and reboot.

More detail is in [DESIGN.md](DESIGN.md).

## Running the tests

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe tests\test_body.py
```

The suite targets Windows 11 with Git for Windows. On Linux, 61 of the 85 tests pass; the other 24 exercise Windows paths, junctions and process handling. The `stub_*.py` and `mcp_probe.py` files are end-to-end checks that need a signed-in Claude Code installation.

## Running the runtime

This repository is not packaged for reuse. It expects a home directory with a particular layout, a Telegram bot, and Claude Code signed in. `.env.example` lists the settings; paths in `config/*.json` and the defaults in the code use the placeholder `C:\Users\user`.

## Status

Reference only. Issues and pull requests are not accepted, and no licence is granted.
