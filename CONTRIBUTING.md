# Contributing

Issues and pull requests are welcome. For anything bigger than a fix, open an issue first.

## Before you open a pull request

- `python tests/run.py` passes. It needs no account, model or network. CI runs it on Windows, Linux and macOS.
- A fix comes with a test that fails without it.
- Each file says at the top what it is for, and comments explain why, not what. The code's own terms are in [DESIGN.md](DESIGN.md#vocabulary).
- No real names, messages, keys or paths. Tests use invented ones.

## Easy to merge

- **An engine or a channel.** One file each: see [Engines](docs/ENGINES.md#write-an-engine) and [Channels](docs/CHANNELS.md#write-a-channel). Say whether you ran it for real and for how long. "Written from docs, never run" is a fine answer.
- **Reports from real machines**, above all macOS and the engines and channels nobody has run. See the [tester's guide](docs/TRYING.md).

## Reviewed closely

- **Guard, approvals, identity.** Say what the change newly blocks or allows, and test both.
- **Prompt aids.** New help for the model needs a reason, a switch in `body/parts.py`, and a trial case that fails without it.

Found a vulnerability? See [SECURITY.md](SECURITY.md#report-a-vulnerability).

Contributions are licensed under [Apache 2.0](LICENSE).
