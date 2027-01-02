# Taking part

Issues and pull requests are welcome. For anything larger than a repair, open an issue first, so that nobody builds what won't be taken.

**Before you send it**

- `python tests/run.py` passes. It needs no account, no model and no network, and takes about a minute. GitHub runs it on Windows, Linux and macOS for every pull request.
- A repair comes with a test that fails without it.
- Every file says at its top what it is for, and a comment says why, not what. The words that the code uses for its parts are in the README, under *Vocabulary*.
- Nothing of a real agent or its person is in it: no names, messages, keys or paths of your computer. Tests use made-up ones.

**What is easiest to take**

- An engine or a channel: one file each, as [docs/ENGINES.md](docs/ENGINES.md) and [docs/CHANNELS.md](docs/CHANNELS.md) describe. Say whether you have run it for real, and for how long. "Written from the documentation, never run" is an honest answer, and it is written down as such.
- A report of what went wrong on a real machine, above all on a Mac and with the engines and channels that nobody has run yet. [docs/TRYING.md](docs/TRYING.md) says what to look at and what to leave out.

**What is looked at longest**

- The guard, the approvals, and who counts as the operator. A change there names what it newly refuses or lets through, and its tests have both: what must be refused and what must not.
- More help for the model. What the runtime tells a model has to earn its place: it goes into `body/parts.py` with a reason and a switch, and comes with a task for `scripts/trial.py` that goes wrong without it.

A hole in its security doesn't belong in an issue as such; [SECURITY.md](SECURITY.md) says how to tell of one.

What you send in is under the same licence as the rest, [Apache 2.0](LICENSE).
