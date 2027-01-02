# Design

How Perseverantia is built and why. New here? Start with the [README](README.md).

```mermaid
flowchart LR
    msg(["Message<br/>or schedule"]) --> inbox["Saved<br/>to disk"]
    inbox --> ctx["Context<br/>your rules, today,<br/>related memories"]
    ctx --> run["Model run"]
    run --> reply["Reply"]
    reply --> log["Log, commit,<br/>push"]
    run <--> guard["Guard<br/>checks every<br/>tool call"]
```

Every message and scheduled task takes this path, one at a time.

## Principles

1. **Two trees.** The home holds the agent: identity, memory, work. This repository holds code and configuration. Neither contains the other.
2. **The runtime doesn't edit itself.** The agent changes its own files freely and proposes changes to the runtime.
3. **One session per day, resumed.** The previous design started a fresh process 35 to 79 times a day and reloaded 25,000 to 35,000 tokens each time.
4. **A thin start.** Date, handoff, your rules and today so far. Health data stays in a log the agent can query.
5. **Nothing self-written is pushed at startup.** Lessons live in memory and come up when relevant.
6. **Scripts over models.** Indexing, backups and log rotation are code. Work that needs judgment but not the agent runs in a throwaway session with a stricter guard.
7. **Explicit configuration.** Hooks, settings and MCP servers are written from one place and compared before every run.
8. **The model is a part.** Whatever depends on one program lives in one file.
9. **Help for the model is temporary.** Every [prompt aid](docs/PARTS.md) has a reason, a switch and a test. Limits, keys and records have no switch.
10. **Push only what the agent can't know to look up**: its rules, what happened since the handoff, and a few related memories.
11. **Two disks for anything irreplaceable.** The home is pushed after every run and sealed into a backup every night.

## Sessions

- Messages and scheduled tasks go through one session, one run at a time. The nightly handoff closes it.
- The runtime puts the startup context into the first prompt itself. Claude Code passes on only 10,000 characters of a hook's output.
- A session also closes early past a set number of tokens or compactions.
- If runs keep failing with the same words, the next one gets a new session. Usage limits, outages and timeouts don't count.
- Your message reaches a running task between two steps where the program allows it. Otherwise you get a "busy" line and go first afterwards.
- At a usage limit the fallback model takes over. If that is capped too, tasks wait inside their time window and messages queue.
- An outage costs nothing that was due. A real failure is tried three times, then reported.

## Memory

- **Files are the memory.** The SQLite index is rebuilt nightly and can be deleted at any time.
- **Search** fuses BM25 with embeddings, then a small model reranks the best sixty. Without the models it falls back to keywords and says so. [Benchmarks](docs/BENCHMARKS.md#memory-search)
- **Unprompted recall** attaches up to three memories that share rare words with your message. It takes milliseconds and no model. Corrected or outside memories never come this way.
- **Provenance** is required. Quotes of you are checked against your real messages, and outside text stays marked.
- **Corrections supersede.** The old memory stays, labeled with the reason: it was wrong, or the world changed. `as_of` searches still see it, to the minute. Memories derived from it are marked for review, never rewritten. A log entry or summary that still says the old thing is shown with what holds now.
- **Two accounts can stay open.** A memory says whether it was told, observed or inferred. Two that contradict each other are both shown as disputed until one is settled.
- **Checks.** A memory can say how to see that it still holds: a file that exists, a line in it. Checks run each morning and whenever the memory is shown. [Formats](docs/FORMATS.md#checks)
- **Outcomes and promises.** What the agent expects comes back on a set day, and what it promised stays until it is kept or withdrawn. Mistakes it records become permanent questions in the [exam](docs/EXAM.md#the-agents-own-mistakes).
- **Projects.** Work that takes weeks has one file with its goal, decisions and failed attempts. A later entry settles an earlier one, and whatever still stands is shown, however old.
- **Overlooked.** Records depend on the agent writing them, and a session can break off. The job that sums up a day also names what was promised, decided or corrected and stands only in the log. The runtime checks the words, and the agent decides.
- **Where things stand** is worked out from these records on request and at every model change. Nobody maintains it, so it can't go stale.
- **Records are the long-lived part.** Their [format](docs/FORMATS.md#versions) has a version, old homes are read as they are, and an export opens without this runtime.
- **Nightly**, each day becomes a digest and a summary. Missed days are caught up.
- **Every morning**, messages, session records and memory files are checked against each other. Anything missing is reported once.

## Side work

Long work and second opinions go to a separate session with copies of the named files and nothing else. The agent keeps answering meanwhile and is woken with a report. Commands run only inside a real sandbox. [Side work](docs/SIDE-WORK.md)

## Changing the runtime

1. The agent edits its own clone and runs the tests there.
2. It submits a proposal: reason, files, diff, test result.
3. You see every file by name and answer `ok <id>`, `no <id>` or `later <id>`. No model is involved.
4. On `ok`, the runtime copies exactly those files, runs the tests, commits and restarts.
5. If anything fails, or the power does, the originals come back.

An `ok` covers one attempt at the files you were shown. If they change afterwards, you are asked again. Proposals that touch the guard, approvals, engines or tests say so. The `.env`, state folder, virtual environment and `.git` are off limits.

## Safety

- **The guard** parses Bash, PowerShell and cmd into statements and resolved paths, including nested `bash -c` and `powershell -Command`. It refuses what it can't read.
- **It blocks** writes to the runtime, killing the runtime, recursive deletes of protected folders, opening key files, force-push, foreign MCP servers and a short list of system commands.
- **It is a seatbelt, not a wall.** A script written to a file and then run gets past it, so the runtime also compares itself with its last commit before every run.
- **Secrets** are scanned for before every commit and push. Runtime keys live outside both trees and are never passed to the model's program.
- **Background jobs** have no shell, read only the home and write only to their output folder.

Limits and threat model: [SECURITY.md](SECURITY.md).

## Staying up

- A lock file prevents two instances. A leftover run from a crashed one is ended first.
- The supervisor restarts on a crash, with backoff.
- The watchdog runs every five minutes, started by the system, and shares no code with the runtime. It restarts a dead process, or one whose heartbeat is over 15 minutes old.
- One broken entry in the agent's `drives.json` costs only that entry.
- Everything starts at sign-in. On Linux, `loginctl enable-linger` starts it without one.
- Platform differences live in three files: `body/machine.py`, `body/procs.py` and `body/service.py`.

## Vocabulary

The code and the agent's own files have their own terms. The docs, the setup and the web page use the common ones.

| In the code | In the docs |
|---|---|
| body | runtime |
| self tree, home | agent home (`AGENT_HOME`) |
| breath | run: one call of the model within the day's session |
| drive | scheduled task |
| mind | model |
| clerk, housekeeping | background job in a throwaway session |
| part | prompt aid |
| pilot light | watchdog |
| Operator, Agent | you, and the agent |

## Repository map

| Path | Contents |
|---|---|
| `body/` | The runtime. `main.py` is the loop, `session.py` the day's session, `boot.py` the startup context |
| `body/engines/`, `body/channels/` | One file per model program, one per chat service |
| `body/direct/` | The built-in agent loop for direct API access |
| `body/scheduler.py`, `outage.py`, `owed.py`, `outbox.py` | Schedules, and what stays due after a failure |
| `body/proposals.py`, `approvals.py`, `apply.py`, `workshop.py` | Runtime changes |
| `body/shell.py`, `removal.py`, `protect.py`, `hooks/` | The guard |
| `body/secrets.py`, `sync.py`, `backup.py`, `records.py` | Secret scan, git sync, backups, morning check |
| `body/skills.py`, `habits.py`, `parts.py`, `exam.py`, `manner.py` | Skills, prompt aids, model exam, handover |
| `body/lasting.py`, `checks.py`, `outcomes.py`, `projects.py`, `standing.py` | The records: what they share, checks, expectations and promises, long work, your rules |
| `body/bearings.py`, `overlooked.py` | Where things stand, worked out from the records, and what never got into them |
| `body/side.py`, `sandbox.py`, `room_tools.py` | Side jobs, second looks and the sandbox for commands |
| `memory_mcp/` | MCP server and memory index |
| `scripts/` | Everything you run by hand |
| `tests/` | Unit tests, plus `benchmark_recall.py` |
