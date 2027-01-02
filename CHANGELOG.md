# Changes

What is new for whoever runs a copy. Releases are tags (`v1.0.0`); until there is one, `scripts/update.py` takes the newest commit.

## Not released yet

**A licence.** Apache 2.0. Before this there was none.

**Runs on more.** Windows, Linux and macOS (on the last only the tests have been run, no whole agent). The model is reached through Claude Code, the Antigravity CLI, Codex, Grok Build, Copilot CLI or Qwen Code, or directly through a model's API or a server on your own computer. The README says which of them have been run for real.

**Sets itself up.** `setup.cmd` or `sh setup.sh` asks some ten questions, installs, signs in and tries it, each with a yes of its own, and opens the page at the end. On its first day the agent writes first.

**More places to talk.** Telegram, Discord, Slack, Matrix, Signal, e-mail and a page on your own computer, as one conversation. Programs can wake the agent through the page.

**Memory that can be checked.** Words quoted from you are looked up in what you wrote; what came from outside is marked. A reranking model orders what search finds. Entries can be opened whole. Memories that may bear on a message come with it, unasked. Memories of other assistants can be imported, and words can be erased from everything, the git history included.

**Habits become skills.** What took several tries, or came back a third time, is kept with a script for what is the same each time. The last breath of a day is asked for it, and a clerk drafts from a month of work what nobody had noticed; the body looks up in its records whether the drafts are true. It is counted which skills are opened, and `scripts/trial.py --skill` measures whether one helps. `docs/SKILLS.md`.

**A page for everything daily.** Chat, proposals, plan, memory, skills and settings in the browser, with no account.

**Less for models that need less.** Every reminder and overview has a switch for each model, and `scripts/trial.py` measures whether it is needed.

**An exam before the mind is changed.** `scripts/exam.py`, or the page under Settings, makes everyday messages from the agent's own rules, memories, skills and promises, has the old mind and the new one answer them in a copy of its home, and says what would be lost. [docs/EXAM.md](docs/EXAM.md) has how, and what it doesn't show. When the mind does change, the one that goes picks some of the agent's own exchanges and writes a letter for the next one (`identity/voice.md`, `identity/letters/`), which then sounds more like the agent, though not the same.

**Stopped with a word.** `/stop`, `/pause`, `/go` and `/status` from any chat, without the model, and a limit for the tokens of a day.

**Looked after.** Locked backups, updates that are tested apart first, a call to an alarm clock of yours, and a check after each breath that the guard was really asked. Drives and wake-ups can name a check that says whether there is anything to do.

**Repaired after a review by two who did not know the code.**

- *Memory.* The search index is built anew in one step: a night that breaks off, or a file that can't be read, no longer leaves it empty. What had to be left out is named. A memory is kept while the index is in use.
- *Nights.* Clerical work that came to nothing counts as failed, is tried again and is then told to you; it used to count as done. The summary of a week has its Sunday in it, and that of a month its last days.
- *Messages.* One that broke off halfway goes on with the rest on the channel that stands in, neither twice nor with a gap. Answers stand under what they answer.
- *The body.* It is no longer ended when the computer wakes from sleep. Two approvals at the same moment are both kept. A clock that is set back holds up no drive, and a number in `.env` that is none no longer keeps the body from starting.
- *The guard.* It refuses your own keys and sign-ins as well as the body's (SECURITY.md), the keys' place by its variable, writing to the body's state through a database or a program, and what hides in `trap`, `watch`, `parallel`, `Start-Process` or `ssh localhost`. It no longer refuses to list files by name.
- *The setup.* `--set` with a name or an engine that doesn't exist is refused before anything is done, and an engine that is given keeps the others from being looked for. An update no longer takes another kind of line end for new packages.

**Less can get lost, and what does is missed.** The setup asks for a folder for the locked copies and makes the first at once; while there is none, the page and `scripts/status.py` say that there is only one copy. The full session records, which Claude Code deletes after thirty days, are sealed there as well, each once. The night writes the record of every day that was missed, where it used to go back one day only, and of a failure in it you now hear. Messages, memories and state are on the disk before they count as written. Each morning the body looks for what is not on record (`body/records.py`) and tells you once; on a computer that is off at night it first does the night's work.

**Changed.** The setting `TELEGRAM_BOT_TOKEN` and other keys move from `.env` to a file of their own; the setup does it. `body/telegram.py` is now `body/channels/telegram.py`.
