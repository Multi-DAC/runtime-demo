# Tester's guide

For anyone running this for a week to say how it went. Only its makers have set it up so far, so whatever trips you up is useful, most of all what seems too small to mention.

## Before you start

- **Read [SECURITY.md](../SECURITY.md).** Use a spare computer, a virtual machine or a separate user account.
- **Use your own model account.** The agent uses tokens while you're away. Set a daily limit in setup and check usage on the first evening.
- You need Python 3.12+ and git.

```bash
git clone https://github.com/Multi-DAC/perseverantia
```

## First hour

Don't ask for help. Write down where you would have.

1. Run `setup.cmd` or `sh setup.sh`. Note the time until the agent first writes, and every question you didn't understand.
2. On its page, tell it a rule to follow, a fact about you that will matter later, and a job for every morning.
3. Open every tab. What did you expect, and what was there?

## First week

| Check | How |
|---|---|
| Does it remember? | On day three, mention something that depends on day one |
| Does it follow the rule? | After a night, and after a long chat |
| Does it do the morning job? | Turn the computer off over one and see what it says |
| Does it learn? | Have it do something fiddly twice, days apart. Is there a skill now? |
| Can you stop it? | Send `/stop` while it is working |
| Is it worth having? | What did you keep asking for, and what did you stop asking for? |

Have two models? Run the [exam](EXAM.md) at the end and say whether it matches your impression.

## Report

Open an issue or write to whoever asked you. Include:

- OS, engine, model and channel
- What you did, expected and got
- The surrounding lines of `body.log` from the state folder, and the output of `python scripts/status.py`

**Read it before you send it.** Logs can contain names of people, files and tasks. Never send the home, the state folder or a key. Security issues go [here](../SECURITY.md#report-a-vulnerability).

"I gave up at the third question" is a complete report.

## Uninstall

```bash
python scripts/autostart.py remove
```

Then delete:

- the agent's folder, and this one (the state folder is in it, unless you put it elsewhere)
- the keys: this agent's file in `~/.agent-keys/`, or the whole folder if it was your only agent. Revoke bot tokens where you made them

What remains is your backup folder and the session records of the model's program (for Claude Code, in `~/.claude/projects`).
