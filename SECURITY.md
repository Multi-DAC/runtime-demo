# Security

> [!WARNING]
> **The agent can do anything your user account can do.** It runs without permission prompts, because nobody is there to answer them. The guard stops mistakes. It doesn't stop an agent that writes a script and runs it, and nothing inside the same account could.

## Before you start

- **Isolate it.** Use a separate account without admin rights, a virtual machine or a spare computer.
- **Keep it away from your life.** Don't run it where you are signed in to your bank, employer or email, unless you would hand those over.
- **Keep a backup it can't delete.** Name a backup folder in setup and sync that folder somewhere this account can't reach older versions.
- **Assume prompt injection works.** If the agent can read untrusted text and reach something precious, the two will meet one day.

`/stop` from any channel ends the current run and holds everything else, without asking the model. It can't undo what was already sent, or stop a program left running on its own.

## Threats and defenses

| Threat | What the runtime does | What remains |
|---|---|---|
| A stranger messages the agent | Only the private chat with your confirmed account is read | Someone who takes over your account is you |
| Orders hidden in web pages, email or files | Outside text is marked, in memory too | No model is proof against injection |
| Poisoned memory | Quotes of you are verified; sources are required | Memories can still be wrong, but they leave a trace |
| The agent edits its runtime | The guard blocks it; changes need your `ok <id>` | A script can get past the guard. Differences are reported before every run |
| Forged approval | `ok` counts only from you, for the files you saw, for one attempt | `AGENT_MAY_PASS_ON_APPROVALS=1` turns this off |
| Leaked keys | Key files are blocked; commits and pushes are scanned | A script can still open them |
| Borrowed tools | Only MCP servers in `config/mcp.json` are allowed | Each server you add is another target |
| The guard is switched off | Hook settings are compared before every run; afterwards the record is checked for unguarded commands | A program that stops calling hooks is noticed after the run, not before |

A [side job](docs/SIDE-WORK.md) gets copies of the files named for it and no keys, channels or memory. With web access it can send those copies out. Its commands run only in a sandbox without a network, and not at all where there is none.

Email counts only if your own mail server vouches for the sender, and it can never approve anything. Security settings are read from `.env` alone, not from environment variables.

## The web page

It listens on localhost only, needs a passphrase (stored as a digest), and rejects other host names and requests from other sites. Programs use their own key: text sent to `/event/` is marked as nobody's instruction, and nothing sent with the key can approve a change. Keys, channels and your identity can't be changed there.

## Where the keys are

| What | Where | Who gets it |
|---|---|---|
| Channel tokens, page key, API key, backup passphrase | `~/.agent-keys/`, readable by your user only | The runtime and its MCP server. Not the model's program, git, tests or scripts |
| The model program's sign-in | Wherever that program keeps it | That program |
| Other settings | `.env` | No secrets; setup moves them out |

A key you set as an environment variable instead goes to every program you start, these included.

The guard also blocks `.ssh` and `.gnupg` private keys, sign-ins for cloud tools, git, npm and Docker, and browser profiles. ssh and git themselves keep working.

**Before each commit**, credential files are left out, and known keys and exact token formats are removed from the committed text. Look-alikes are reported. If the scan fails, nothing is committed.

**Before each push**, every new commit is scanned, including those the agent made. A hit stops the push and tells you where. After checking one yourself, allow it with `git config agent.passed <commit>`. Public repositories are refused unless you allow them. A `git push` the agent runs itself skips both checks.

**Key leaked?** Revoke it (`/revoke` at @BotFather, or the provider's page) and run setup again.

## Who sees your data

| Who | What |
|---|---|
| The model's provider | Everything the agent reads and writes, unless the model is local. An [exam](docs/EXAM.md) with another maker's model shows that company a copy of the home, except `private/` |
| Telegram, Discord, Slack, your mail provider, an unencrypted Matrix server | Your messages |
| Signal, the local page | Nobody but you and the agent |
| Your git host | The agent's home. Keep the repository private |
| Microsoft's speech service | The text of replies, if you turn on spoken ones. Your own voice is transcribed locally |
| The host of `AGENT_ALARM_URL` | That this computer is on, every four minutes |

## Built-in checks

- The guard refuses calls it can't parse, and when it crashes or takes over ten seconds. Programs differ when a hook never starts: see [Engines](docs/ENGINES.md#hooks).
- Differences between the runtime and its last commit are reported once each. Packages in `.venv` aren't compared.
- A half-applied change is rolled back before the runtime restarts.
- Git runs no hooks from a repository. Other settings in `.git/config`, such as filters, still apply.
- Dependencies are pinned by version and checksum.
- Updates are tested in a separate folder first. `--back` undoes one.
- Backups use AES-256-GCM and are read back in full before they replace an older one.
- Exams run in a copy, without channels or web, and with read-only commands. Engines without a guard can't hold one.

## Skills and MCP servers

An MCP server runs with your rights, and the agent reads what it returns. Add only what you would run yourself. The same goes for skills and scripts from elsewhere.

The agent's own skills come from its work, which includes what it has read, so a hostile page could end up in one. Drafts wait for a decision and their evidence is checked. Skills the agent saves itself appear on the page under **Skills**. Look there now and then.

## Erase for good

```bash
python scripts/erase.py "the exact words" --history
```

This removes the words from the home, its databases and file names, the runtime's state, session records and the index. `--history` rewrites every commit too. Files it can't edit are listed for you.

It can't reach pushed remotes, backups, or companies that carried the messages. `agent-….backup` files rotate out within two weeks. `sessions-….backup` files are kept forever, so delete the older ones yourself; what is still on this computer is sealed again without the words.

## Report a vulnerability

Issues are public. Say only that you found something and in which file, without how to exploit it, and wait to be asked for the rest. If you run a copy, it is yours to look after.
