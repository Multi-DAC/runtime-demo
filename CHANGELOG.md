# Changelog

Releases are tags (`v1.0.0`). Until the first one, `scripts/update.py` installs the newest commit.

## Unreleased

### Added

- **Engines:** Antigravity CLI, Codex, Grok Build, Copilot CLI, Qwen Code and direct API access, next to Claude Code. The [README](README.md#engines) says which have run for real.
- **Platforms:** Linux, and macOS (test suite only so far).
- **Setup:** a guided installer that asks before every install and sign-in. On day one the agent writes first.
- **Channels:** Discord, Slack, Matrix, Signal, email and a local web page share one conversation with Telegram. Programs can wake the agent over HTTP.
- **Web page:** chat, proposals, plan, memory, skills and settings.
- **Memory:** verified quotes, marks on outside text, a reranker, unprompted recall, imports from other assistants, and permanent erasure.
- **Skills:** saved from repeated work, drafted from a month of records, counted and testable. [Skills](docs/SKILLS.md)
- **Prompt aids:** an off switch per model and `scripts/trial.py` to test them. [Prompt aids](docs/PARTS.md)
- **Model exam:** `scripts/exam.py` shows what a new model would lose. [Model exam](docs/EXAM.md)
- **Memories that check themselves:** a memory can carry a small check and is marked once it fails.
- **Outcomes:** what the agent expected comes back on its day. `scripts/exam.py --mistakes` retests its own recorded mistakes, and `--core` asks every model the same ten questions.
- **Projects:** long work keeps one record of its goal, decisions and failed attempts.
- **Records that last:** a correction says why and marks what was derived from it. Decisions can be reversed and questions answered without deleting anything. Promises stay until they are kept. Two accounts can stay disputed. Every record names the model that wrote it. [Formats](docs/FORMATS.md#versions)
- **Since then:** an old log entry or summary that says what was corrected later is shown with what holds now.
- **Overlooked:** a nightly job names promises, decisions and corrections that stand only in the log. The agent decides what goes on record.
- **Where things stand:** worked out from the records on request, and shown to a model that takes over.
- **Export:** `scripts/export.py` writes the home, all messages and all runs into one open file.
- **Side work:** long jobs and second opinions in a separate session, with a sandbox for commands. [Side work](docs/SIDE-WORK.md)
- **Handover:** the outgoing model picks voice samples and writes the next one a letter.
- **Proposals in the chat:** `/show <id>` sends every line of a proposed change. Before, only the web page did.
- **Control:** `/stop`, `/pause`, `/go`, `/status` and a daily token limit, all without the model.
- **Safety net:** encrypted backups with full session records, updates tested before they are installed, an external alarm, and a check after each run that the guard was asked.
- **License:** Apache 2.0.

### Changed

- The project is called **Perseverantia** now. It was `runtime-demo`; old links still lead here.
- Setup, web page, chat notices and scripts use the same common words as the docs: runtime, run, scheduled task, model, background job, prompt aid. Setup questions `mind`, `spare` and `clerk` are now `model`, `fallback` and `background`.
- Switching off a prompt aid no longer takes away the tools that write records, or the mark on a memory that no longer holds.
- `remember` asks how the agent knows (`basis`) and, for a correction, why. `settle_outcome` is now `settle`.
- Keys such as `TELEGRAM_BOT_TOKEN` move from `.env` to their own file. Setup does it for you.
- `body/telegram.py` is now `body/channels/telegram.py`.
- Messages, memories and state are written to disk before they count as received.
- Every missed day gets its record, not just the last one. A morning check reports anything missing.
- Documentation rewritten: shorter, with charts, and all measurements in [Benchmarks](docs/BENCHMARKS.md).

### Fixed

- **Search** finds projects, outcomes, promises and rules, as soon as they are written and from the first day on.
- **Memory as of an earlier day** includes what was let go since, leaves out what was written later, and can be asked for by the minute.
- **Nothing is spoilt by writing:** a file that isn't UTF-8 is refused instead of losing its umlauts.
- **Morning check:** tells each loss once, also a second one in the same file, and one that was written and lost between two checks.
- **Same call twice:** a tool call repeated because its answer got lost gives the same record, not a second one.
- **Searching** no longer waits for the nightly rebuild.
- **Projects** go by the dates written in them, so a restored home no longer makes all of them look new.
- **Memory:** an interrupted rebuild or unreadable file no longer leaves the index empty, and a memory is saved even while the index is busy.
- **Nightly jobs:** empty results count as failed and are retried. Weekly summaries include Sunday, monthly ones the last days.
- **Messages:** a partly sent message continues on the fallback channel without gaps or repeats.
- **Wake-ups:** a note of any length is kept whole. It was cut at 1,000 characters without a word about it.
- **Files edited by hand:** the mark that Notepad and Windows PowerShell put before a text no longer makes a file unreadable.
- **Scheduled tasks:** one that was due while the computer was off is reported as missed, also after midnight or several days.
- **Runtime:** survives waking from sleep, a clock set back and invalid numbers in `.env`. Two simultaneous approvals both count.
- **Setup:** unknown engines or settings are refused before anything happens. Updates keep a file's line endings.

### Security

- The guard now covers your own keys and sign-ins, the key folder by variable, runtime state changed through a database or program, and commands hidden in `trap`, `watch`, `parallel`, `Start-Process` or `ssh localhost`.
