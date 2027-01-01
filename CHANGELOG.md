# Changes

What is new for whoever runs a copy. Releases are tags (`v1.0.0`); until there is one, `scripts/update.py` takes the newest commit.

## Not released yet

**A licence.** Apache 2.0. Before this there was none.

**Runs on more.** Windows, Linux and macOS (on the last only the tests have been run, no whole agent). The model is reached through Claude Code, the Antigravity CLI, Codex, Grok Build, Copilot CLI or Qwen Code, or directly through a model's API or a server on your own computer. The README says which of them have been run for real.

**Sets itself up.** `setup.cmd` or `sh setup.sh` asks, installs, signs in and tries it, each with a yes of its own.

**More places to talk.** Telegram, Discord, Slack, Matrix, Signal, e-mail and a page on your own computer, as one conversation. Programs can wake the agent through the page.

**Memory that can be checked.** Words quoted from you are looked up in what you wrote; what came from outside is marked. A reranking model orders what search finds. Entries can be opened whole. Memories that may bear on a message come with it, unasked. Memories of other assistants can be imported, and words can be erased from everything, the git history included.

**Less for models that need less.** Every reminder and overview has a switch for each model, and `scripts/trial.py` measures whether it is needed.

**Stopped with a word.** `/stop`, `/pause`, `/go` and `/status` from any chat, without the model, and a limit for the tokens of a day.

**Looked after.** Locked backups, updates that are tested apart first, a call to an alarm clock of yours, and a check after each breath that the guard was really asked. Drives and wake-ups can name a check that says whether there is anything to do.

**Changed.** The setting `TELEGRAM_BOT_TOKEN` and other keys move from `.env` to a file of their own; the setup does it. `body/telegram.py` is now `body/channels/telegram.py`.
