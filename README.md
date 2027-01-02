<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.svg">
    <img src="docs/assets/banner-light.svg" alt="Perseverantia. One agent. Any model. Every day." width="100%">
  </picture>
</p>

<p align="center"><strong>A persistent AI agent that keeps its memory, rules and promises when you change the model.</strong></p>

<p align="center">
  <a href="https://github.com/Multi-DAC/perseverantia/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/Multi-DAC/perseverantia/tests.yml?branch=main&style=flat-square&label=tests" alt="Test status"></a>
  <img src="https://img.shields.io/badge/python-3.12+-2f6b4f?style=flat-square" alt="Python 3.12 or newer">
  <img src="https://img.shields.io/badge/runs_on-Windows_|_Linux_|_macOS-2f6b4f?style=flat-square" alt="Runs on Windows, Linux and macOS">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache_2.0-2f6b4f?style=flat-square" alt="License: Apache 2.0"></a>
  <img src="https://img.shields.io/badge/status-pre--release-9a4a1c?style=flat-square" alt="Status: pre-release">
</p>

<p align="center">
  <a href="#quick-install">Install</a> ·
  <a href="#by-the-numbers">Benchmarks</a> ·
  <a href="#documentation">Docs</a> ·
  <a href="SECURITY.md">Security</a> ·
  <a href="DESIGN.md">Design</a>
</p>

Perseverantia keeps one agent running on your own computer, day after day. It answers your messages, does scheduled work, remembers what matters, and recovers by itself after a crash or reboot. The agent is a folder of plain files. The model is a setting.

The name is Latin for steadfastness: models come and go, and the agent carries on.

It is written for seven [engines](#engines). Two have passed a live check so far: Claude Code and Google's Antigravity CLI.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/page-dark.png">
    <img src="docs/assets/page-light.png" alt="The chat page. A potter says a new red glaze goes into the kiln tomorrow; the agent recalls that this glaze needs another kiln and says so." width="85%">
  </picture>
  <br><sub>The local page, with an invented potter and a real reply by Opus 5.6. Nobody asked about the other kiln. The agent remembered it.</sub>
</p>

## Features

<table>
<tr><td width="27%"><b>One agent, any model</b></td><td>Identity, memory, rules and promises are files, so they survive a model change. The outgoing model picks samples of the agent's voice and writes the next one a letter.</td></tr>
<tr><td width="27%"><b>Memory you can check</b></td><td>Keyword search out of the box, search by meaning with a reranker as an option. Every memory names its source, quotes of you are verified against what you wrote, and corrections supersede instead of overwriting, with the reason. An old log entry that says otherwise is shown with what holds now.</td></tr>
<tr><td width="27%"><b>Unprompted recall</b></td><td>Relevant memories arrive with your message, before the agent knows it should look.</td></tr>
<tr><td width="27%"><b>Habits become skills</b></td><td>Work that took three tries is kept as a <a href="https://agentskills.io">skill</a>. A weekly job mines the last month for more.</td></tr>
<tr><td width="27%"><b>Long work</b></td><td>Projects keep their decisions and failed attempts, and a promise stays until it is kept. A nightly job points out what was promised or decided and never written down. Ask where things stand, and it is worked out from the records. Side jobs run in a separate, closed-off session while the agent keeps answering you.</td></tr>
<tr><td width="27%"><b>Learns how it turned out</b></td><td>Predictions come back on their day, memories check whether they still hold, and the agent's own mistakes become a test it can retake.</td></tr>
<tr><td width="27%"><b>One conversation everywhere</b></td><td>Telegram, Discord, Slack, Matrix, Signal, email and a local web page share one thread.</td></tr>
<tr><td width="27%"><b>Works on its own</b></td><td>Scheduled tasks, reminders the agent sets itself, and wake-ups when a process exits, a file appears or a webhook calls.</td></tr>
<tr><td width="27%"><b>You approve runtime changes</b></td><td>The agent doesn't edit its own runtime. It proposes, you reply <code>ok</code>, tests run, and a failure rolls back.</td></tr>
<tr><td width="27%"><b>Built to stay up</b></td><td>Supervisor, watchdog, encrypted nightly backups, and a morning check that nothing went missing.</td></tr>
<tr><td width="27%"><b>Less scaffolding, not more</b></td><td>Every prompt aid has an off switch and a trial that shows whether your model still needs it.</td></tr>
</table>

## Quick install

> [!WARNING]
> The agent can do anything your user account can do. Give it its own account, a virtual machine or a spare computer, and read [SECURITY.md](SECURITY.md) first.

You need Python 3.12+ and git.

```bash
# Linux, macOS
git clone https://github.com/Multi-DAC/perseverantia
cd perseverantia
sh setup.sh
```

```powershell
# Windows
git clone https://github.com/Multi-DAC/perseverantia
cd perseverantia
.\setup.cmd
```

Setup asks about ten questions: engine, names, channels, backup folder. It installs and signs in to nothing without a yes, then opens the page, where the agent writes first.

**No account?** Run the whole thing with a scripted stand-in for the model:

```bash
sh setup.sh --auto --set understood=yes --set engine=stub
```

## Commands

`python` is the one in `.venv`.

```bash
python scripts/start.py             # Run the agent in this window
python scripts/autostart.py on      # Start with the system (off, remove)
python scripts/talk.py              # Chat in the terminal
python scripts/status.py            # Health at a glance
python scripts/configure.py         # What is set and what is missing
python scripts/check_engine.py      # Test the engine for real in a throwaway home
python scripts/exam.py              # What would another model lose?
python scripts/trial.py             # Which prompt aids does this model need?
python scripts/side.py              # Side jobs: what runs, and how the last ones ended
python scripts/backup.py            # Encrypted backup (--restore brings it back)
python scripts/export.py FILE.zip   # Everything it knows, readable without this runtime
python scripts/update.py            # See what is new (--yes installs it after testing)
python scripts/import_memory.py     # Import from ChatGPT, Claude or a folder of notes
python scripts/erase.py "words"     # Remove words for good (--history: from git too)
```

From any chat: `/stop`, `/pause`, `/go`, `/status`, and `/show <id>` for every line a proposal would change. They work without the model.

## How it fits together

```mermaid
flowchart LR
    you([You]) <--> channels["<b>Channels</b><br/>Telegram, Discord, Slack,<br/>Matrix, Signal, email, web"]
    channels <--> runtime["<b>Runtime</b><br/>sessions, scheduler,<br/>memory search, guard"]
    runtime <--> engine["<b>Engine</b><br/>Claude Code, Antigravity,<br/>direct API, and more"]
    engine <--> model([Any model])
    runtime <--> home[("<b>Agent home</b><br/>identity, memory, skills,<br/>promises: files in git")]
```

- **Runtime** is this repository. It owns sessions, schedules, limits, approvals and backups.
- **Agent home** is a separate folder in its own git repository. It holds everything that makes the agent who it is.
- **Engines** wrap one program each. Swap the engine and the home stays where it is.
- **The guard** reads every tool call before it runs and refuses a list of dangerous ones.

More in [DESIGN.md](DESIGN.md).

## By the numbers

<table>
<tr><td width="27%"><b>6,896 runs on 117 of 118 days</b></td><td>The first agent on this design, across five Claude models, since September 2026. A second has run on Gemini since November. Both run their own version of the design, not this repository.</td></tr>
<tr><td width="27%"><b>1 session a day</b></td><td>Down from 35 to 79 cold starts, each reloading 25,000 to 35,000 tokens.</td></tr>
<tr><td width="27%"><b>43 of 45 kept</b></td><td>Rules, memories, skills and promises that survived a switch from Opus 5.6 to Haiku 5.5.</td></tr>
<tr><td width="27%"><b>668 tests on 3 systems</b></td><td>No model and no network needed.</td></tr>
</table>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/recall-dark.svg">
  <img src="docs/assets/recall-light.svg" alt="Recall at 5. LoCoMo: keywords 51.1%, embeddings 53.9%, both 55.0%, both with reranker 74.3%. LongMemEval-S: 90.5%, 97.3%, 96.1%, 97.6%." width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/unprompted-dark.svg">
  <img src="docs/assets/unprompted-light.svg" alt="Right answers that depend on an unmentioned memory. With 13 memories: 42% with aids off, 100% with aids on. With about 1,000: 42% and 78%." width="100%">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/switch-dark.svg">
  <img src="docs/assets/switch-light.svg" alt="Kept after switching from Opus 5.6 to Haiku 5.5: Opus on a retake 98%, Haiku 96%, Haiku with aids off 64%." width="100%">
</picture>

- **Recall:** a default install searches by keywords, the 51.1%. The 74.3% needs the [optional models](#search-by-meaning) and, in practice, a graphics card.
- **Unasked:** one sentence in the prompt (`look_first`) does most of it. Bringing memories along by itself showed no clear extra gain.

Most samples are small, and the last two charts come from invented agents. Sizes, intervals and limits are in [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

**What about its voice?** It comes partly from the model. Most of it holds within one maker's family, though blind judges could still tell Haiku from Opus. Expect a different voice from another maker's model; that switch hasn't been measured yet.

## Engines

| Engine | Runs on | Status |
|---|---|---|
| `claude_code` | Claude Code | ✅ Passes the live check |
| `agy` | Google Antigravity CLI (Gemini) | ✅ Passes the live check |
| `direct` | Any model API, or Ollama, LM Studio and llama.cpp | 🧪 Tested against a stand-in server |
| `codex` | OpenAI Codex CLI | 📝 Not run yet |
| `grok` | xAI Grok Build | 📝 Not run yet |
| `copilot` | GitHub Copilot CLI | 📝 Not run yet |
| `qwen` | Alibaba Qwen Code | 📝 Not run yet |
| `stub` | Nothing | Scripted replies for a dry run |

📝 means written from the program's documentation. The live check proves the plumbing: sessions resume, the guard is obeyed, the tools answer. It doesn't measure how well a model does the work.

## Documentation

| Goal | Start here |
|---|---|
| Pick or add a model program | [Engines](docs/ENGINES.md) |
| Connect a chat app, script or webhook | [Channels](docs/CHANNELS.md) |
| Change the model safely | [Model exam](docs/EXAM.md) |
| Teach it repeatable work | [Skills](docs/SKILLS.md) |
| Trim what the model is told | [Prompt aids](docs/PARTS.md) |
| Give long work away | [Side work](docs/SIDE-WORK.md) |
| See every measurement | [Benchmarks](docs/BENCHMARKS.md) |
| Read or write the agent's files | [File formats](docs/FORMATS.md) |
| Run an agent well over months | [Practices](docs/PRACTICES.md) |
| Understand the architecture | [Design](DESIGN.md) |
| Test it and report back | [Tester's guide](docs/TRYING.md) |

## Status

Pre-release. About a third of the code, most of the core included, runs the first agent every day. Setup, the web page, direct API access, backups, skills and the exam are newer, with tests and short live runs behind them. On macOS only the test suite has run so far.

### Search by meaning

Optional. It adds 1 to 5 GB of PyTorch and 2.4 GB of models, and wants a graphics card. On Windows with an NVIDIA card, install the GPU build yourself:

```powershell
.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu130
```

## Contributing

Issues and pull requests are welcome. Missing a channel? Open a feature request. See [CONTRIBUTING.md](CONTRIBUTING.md).

```bash
python tests/run.py      # About a minute; -j 8 uses more cores
```

## Credits

Marking old entries with what holds now, and looking for promises made in passing, are ideas from [Teiresias](https://github.com/nekyialabs/teiresias) by Nekyia Labs. No code was copied.

## License

[Apache 2.0](LICENSE). Designed and operated by Clayton Iggulden-Schnell, built with AI coding tools under his design and review. Libraries and models that setup downloads carry their own licenses.
