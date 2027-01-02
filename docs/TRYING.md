# Trying it for somebody else

For whoever is asked to run this for a while and say how it was. Nobody but its makers has set it up yet, so what you stumble over is the most useful thing that you can report, above all what seems too small to mention.

## Before you start

- **Read [SECURITY.md](../SECURITY.md).** The agent can do whatever your user account can do. The guard stops known mistakes, not an enemy, and there is no container. Use a spare computer, a virtual machine or a user account of its own, without your passwords and papers.
- **Use your own account with the model's provider.** It works by itself and uses tokens when you aren't there. Set a limit for the day when you are asked, and look at what it used on the first evening.
- You need Python 3.12 or newer and git. Until there is a release, take the branch that you were pointed to:

```
git clone -b model-agnostic https://github.com/Multi-DAC/runtime-demo
```

## The first hour

Don't ask the one who sent you. Write down where you would have.

1. Run `setup.cmd`, or `sh setup.sh`. Note how long it took until the agent first wrote to you, each question that you didn't understand, and each thing that you had to look up.
2. Talk with it on its page. Tell it three things: a rule it is to keep to, something about you that will matter later, and one job for each morning.
3. Open every tab once. What did you expect there, and what was there?

## The first week

Use it for what you really want done. Then look at these, since no test can:

- **Does it remember?** Mention something on the third day that hangs on what you told it on the first, without saying so.
- **Does it keep the rule,** also after a night and after a long talk?
- **Does it do the morning job,** each day, at the time? Turn the computer off over one of them and see what it says afterwards.
- **Does it learn?** Have it do something fiddly twice, some days apart. Was the second time quicker? Is there a skill now?
- **Can you stop it?** Send `/stop` while it is at work.
- **Is it any good to have?** What did you go on asking it for, and what did you stop asking it for?

If you can use two models, hold the exam ([EXAM.md](EXAM.md)) at the end of the week, and say whether its report fits what you feel in talking with the other one.

## Telling of it

Open an issue, or write to the one who asked you. What helps:

- the system and its version, the engine and the model, and which channel
- what you did, what you expected and what happened, in your own words
- the lines around it from `body.log` in the body's state folder, and what `python scripts/status.py` prints

**Read what you send first.** The log and the status can hold names of tasks, files and people. Leave them out, and never send the home, the state folder or a key. A hole in the security doesn't go into an issue; [SECURITY.md](../SECURITY.md) says where it goes.

"I gave up at the third question" is a full report.

## Taking it away again

`python scripts/autostart.py remove` takes it out of what the system starts. Then the agent's folder and this one can be deleted. What is left is the folder for the nightly copies, if you named one, and the records that the engine's own program keeps of its sessions (Claude Code: a folder for the agent's home in `~/.claude/projects`).
