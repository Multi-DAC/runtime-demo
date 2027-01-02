# Security

What this runtime protects, what it can't, and what is left to you. Read it before you start an agent.

## The one thing to know

**The agent can do whatever your user account can do.** It runs with its permission prompts switched off, because nobody is there to answer them. A guard looks at each tool call first and refuses a list of things. The guard is a seatbelt, not a wall: it stops mistakes. It does not stop an agent that writes a script and then runs it, and nothing inside the same user account could.

So the wall has to be yours:

- Give the agent a user account of its own, without administrator rights, or a virtual machine, or a computer.
- Don't run it where you are signed in to your bank, your employer or your mail, unless you would hand those to it.
- Keep a backup that this account can't delete. `scripts/backup.py` writes one locked file with everything in it, each night if you name a folder, and seals the full session records beside it; have that folder synced or copied to where this account can't reach the older versions. (`scripts/install_snapshots.ps1` keeps old versions of a whole disk on Windows.)

## Whose words count

An agent that reads mail, web pages and other people's files will meet text that tries to give it orders. This is called prompt injection, and no model is proof against it. What stands behind the model here:

- **One person is listened to.** On each channel a message counts only if it comes from the private chat with the one account named in `.env`, which you proved to be yours with a number that only the setup's screen showed. Everything else is dropped before anything in it is downloaded. E-mail counts only if your own mail server vouches for the sender, and even then no yes in it approves anything.
- **The page is for this computer alone.** It listens on the computer's own address, asks for a passphrase that is kept only as a digest, answers only to its own name, and takes no order from another site. Programs that call the agent (`POST /event/…`) have a key of their own, and what they say is shown as nobody's instruction. What can be set on it is how the agent thinks, the limit for a day, when you are not reminded of a sign-in, and which reminders it gets; and an exam can be begun, which changes nothing but uses some of your account's limit. Keys, channels and whose word counts are set in the terminal, with the setup: so nobody who got hold of an open page can make themselves the one the agent obeys.
- **Memory can't be given false roots.** Words that a memory quotes from you are looked up in what you really wrote. What came from a page, a mail or a file is marked so, for as long as it is kept. Poisoned memory is a known way to turn an agent over weeks; this doesn't make it impossible, but it leaves a trace.
- **Changes to the runtime need that person's own yes.** The message that asks for it names every file the change would touch. Your yes is `ok` and the name of the proposal; a sentence that sounds like a yes is not one. (While a single proposal waits, `ok proposal` will do.) It covers those files as they were then, for one attempt, and nothing else is committed with them. The agent's word that you agreed is not enough, unless you set `AGENT_MAY_PASS_ON_APPROVALS=1`.
- **Settings of this kind are read from the `.env` alone**, where there is one, not from the user's environment, which any program can change.
- **The agent gets its own tools and no others.** Many programs would give it the tool servers in your settings too, and the connectors of your account: your mail, your calendar, your files. Here it has only what is in `config/mcp.json`, until you name others in `AGENT_OTHER_SERVERS`. Each one you add is one more thing that a stranger's text could try to use.

If the agent can both read untrusted text and reach something precious, assume that one day the two will meet.

`/stop` on any channel ends what the agent is doing and holds everything that would start by itself ([docs/CHANNELS.md](docs/CHANNELS.md)). No model is asked. What it has already sent, or a program that it has left running on its own, is not undone by it.

## Where the keys are

| What | Where | Who gets it |
|---|---|---|
| The channels' tokens and passwords, the page's key, the key for a model's API, the backup's passphrase | `~/.agent-keys/`, readable by your user only | The body and its tool server. Not the program that runs the mind, nor any git, test or script. (A key that you set in your user's own environment instead goes to every program you start, these too) |
| The program's own sign-in | Where the program keeps it | That program |
| Everything else in `.env` | The runtime | No secrets; the setup moves keys out of it |

The guard refuses commands and file tools that open the keys. It does the same for your own: the private keys in `.ssh`, `.gnupg`, the sign-ins of cloud programs, git, npm, Docker and the CLIs, and the profiles of browsers. Programs that use them, such as ssh and git, go on working; the agent can't show, copy or send what is in them by a command that names them. A script could still open all of these, since it runs as the same user. If you think a key has got out, take a new one: from @BotFather with `/revoke`, or from the provider's page. Then run the setup again.

What the agent writes is committed after every breath. Before each commit the runtime looks through it. A file whose purpose is to hold a credential is left out, and so is a file that can't be cleaned, such as an archive with one of the body's own keys in it. In an ordinary text, one of the body's keys, a private key or a token in its maker's exact form is taken out of what is committed. What only looks like one is reported. If this look fails, nothing is committed.

The agent can make commits too, and nothing looks at those as they are made. So before each push the runtime looks through every commit that the other side doesn't have yet. If one holds a credential, in a file, a file's name or its message, nothing is pushed, and it says where and what to do. (`git config agent.passed <commit>` lets through what you have looked at yourself.) A repository that anyone can read is not pushed to, unless you allow it. What the agent pushes with a `git push` of its own goes past both of these.

## Who else sees what

- **The model's provider** sees all the agent reads and writes, unless the model runs on your own computer. An exam with another company's model ([docs/EXAM.md](docs/EXAM.md)) shows that company parts of a copy of the home, `private/` excepted, before you have changed anything.
- **Telegram, Discord, Slack, your mail provider**, and the server of a Matrix room without encryption can read the messages. Signal can't. The page never leaves your computer. Don't send passwords over any of the others.
- **Whoever runs the address in `AGENT_ALARM_URL`** learns that this computer is on, every four minutes, and nothing else.
- **Microsoft's speech service** gets the text of every reply, if you turn spoken replies on. What you say is turned into text on your own computer.
- **Your git host** has a copy of the agent's home, if you gave it a remote. Keep that repository private.

## What the runtime checks for itself

- The files that tell a program about its guard are compared before every breath, and written again if they differ. If that fails, there is no breath.
- After each breath the program's own record is compared with the mark that the guard leaves. If commands ran and the guard was never asked, because an update or a setting has switched its hooks off, you are told at once, and so is the agent.
- A guard that crashes, can't read a call or takes too long refuses the call. How far that holds depends on the program: [docs/ENGINES.md](docs/ENGINES.md).
- Whatever in the runtime differs from what was committed is reported to you, once for each difference. The look comes before a breath and the message goes out with it, so it tells you; it doesn't stop anything. The installed packages in `.venv` are not compared.
- A proposal that is being tested when the power fails is taken back before the body starts again. One that can't be committed is not kept.
- A proposal is applied by committing its own files and no others. What else lies changed in the runtime stays uncommitted, and is reported.
- The body's own git runs no hooks from a repository. Other settings in a repository's `.git/config`, such as filters, still apply.
- Third-party packages are pinned to exact versions with their checksums, in `requirements/`.
- Clerical sessions, which read whole days of logs, have no shell, read only the agent's home, and can write only to their output folders.

- Whoever sits an exam does so in a copy of the home, with no channel and a stricter guard: no file outside the copy, only commands that look, no web, none of the tools that show the screen or publish. This only adds to what is refused on any day. On an engine without a guard there is no exam.
- An update is merged and tested in a folder apart, and your copy changes only if everything passed; `--back` undoes it. It says beforehand how many of the files that keep the agent in bounds it would change.
- Each backup is read back whole before it replaces an older one, and nothing of it is written down unlocked on the way.

## Forgetting for good

`python scripts/erase.py "the exact words"` takes them out of the home, every database in it, the names of files, the body's state, what the program keeps of this home's sessions, and the search index, and with `--history` out of every commit. A file that is neither text nor a database is left whole and named, for you to decide. It can't reach what is packed or locked, nor what has left the computer: a remote that the home was pushed to, backups, and the companies whose services carried the messages. It names those at the end. Of the locked copies, those called `agent-…` are replaced one a night, and after two weeks none has the words any more; those called `sessions-…` are never thinned out. If the words must be gone from there too, delete the ones from before: what is still on this computer is sealed anew, without them.

## Adding to it

A tool server in `config/mcp.json` runs with your rights, and what it returns is read by the agent. Add only ones you would run yourself. The same goes for skills and scripts from elsewhere that you put into the home.

Skills that the agent writes come from its own work, and that work includes what it has read. A page that gave it a trick could find its way into one and be followed for months. A draft by a clerk therefore waits until it is taken, its steps can be read on the page before that, and what it claims is looked up in the records. What the agent keeps by itself stands in the day's log under `Agent (skill)` and on the page under **Skills**; look there now and then.

## Telling us of a hole

Issues are public, and a hole that is described there can be used before it is closed. So say in an issue only that you have found one and in which file, without how it is used, and wait to be asked for the rest. If you run a copy, treat it as yours: nobody else looks after it.
