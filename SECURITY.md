# Security

What this runtime protects, what it can't, and what is left to you. Read it before you start an agent.

## The one thing to know

**The agent can do whatever your user account can do.** It runs with its permission prompts switched off, because nobody is there to answer them. A guard looks at each tool call first and refuses a list of things. The guard is a seatbelt, not a wall: it stops mistakes. It does not stop an agent that writes a script and then runs it, and nothing inside the same user account could.

So the wall has to be yours:

- Give the agent a user account of its own, without administrator rights, or a virtual machine, or a computer.
- Don't run it where you are signed in to your bank, your employer or your mail, unless you would hand those to it.
- Keep a backup that this account can't delete. (`scripts/install_snapshots.ps1` makes one on Windows.)

## Whose words count

An agent that reads mail, web pages and other people's files will meet text that tries to give it orders. This is called prompt injection, and no model is proof against it. What stands behind the model here:

- **One person is listened to.** Telegram messages count only from the private chat whose number is in `.env`. Everything else is dropped before anything in it is downloaded.
- **Changes to the runtime need that person's own yes.** The yes covers exactly the files named in the message that asked for it. It holds for one attempt. The agent's word that you agreed is not enough, unless you set `AGENT_MAY_PASS_ON_APPROVALS=1`.
- **Settings of this kind are read from the `.env` alone**, where there is one, not from the user's environment, which any program can change.
- **Another agent's tools are refused.** Some programs give every session the tool servers in your own settings. The guard lets in only those in `config/mcp.json` and those you name.

If the agent can both read untrusted text and reach something precious, assume that one day the two will meet.

## Where the keys are

| What | Where | Who gets it |
|---|---|---|
| Telegram's bot token, the key for a model's API | `~/.agent-keys/`, readable by your user only | The body and its tool server. Not the program that runs the mind, nor any git, test or script |
| The program's own sign-in | Where the program keeps it | That program |
| Everything else in `.env` | The runtime | No secrets; the setup moves keys out of it |

The guard refuses commands and file tools that open the keys. A script could still open them, since it runs as the same user. If you think a key has got out, take a new one: from @BotFather with `/revoke`, or from the provider's page. Then run the setup again.

What the agent writes is committed after every breath. Before each commit the runtime looks through it. A file whose purpose is to hold a credential is left out; one of the body's own keys, a private key or a token in its maker's exact form is taken out of what is committed; what only looks like one is reported. If this look fails, nothing is committed. A repository that anyone can read is not pushed to, unless you allow it.

## Who else sees what

- **The model's provider** sees all the agent reads and writes, unless the model runs on your own computer.
- **Telegram** can read the messages: bots have no end-to-end encryption. Don't send passwords there.
- **Microsoft's speech service** gets the text of every reply, if you turn spoken replies on. What you say is turned into text on your own computer.
- **Your git host** has a copy of the agent's home, if you gave it a remote. Keep that repository private.

## What the runtime checks for itself

- The files that tell a program about its guard are compared before every breath, and written again if they differ. If that fails, there is no breath.
- A guard that crashes, can't read a call or takes too long refuses the call. How far that holds depends on the program: [docs/ENGINES.md](docs/ENGINES.md).
- Whatever in the runtime differs from what was committed is reported to you once, before the next breath.
- The body's own git runs no hooks from a repository. Other settings in a repository's `.git/config`, such as filters, still apply.
- Third-party packages are pinned to exact versions with their checksums, in `requirements/`.
- Clerical sessions, which read whole days of logs, have no shell, read only the agent's home, and can write only to their output folders.

## Adding to it

A tool server in `config/mcp.json` runs with your rights, and what it returns is read by the agent. Add only ones you would run yourself. The same goes for skills and scripts from elsewhere that you put into the home.

## Telling us of a hole

The project takes no issues or pull requests at the moment. If you run a copy, treat it as yours.
