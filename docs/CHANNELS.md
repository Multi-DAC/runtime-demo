# Channels: where Operator and the agent write to each other

All channels are one conversation. Whatever Operator writes, anywhere, lands in one inbox, and the answer goes to where
they wrote last. What the agent says unasked goes there too. When a channel doesn't take a message, the next one in the
list does. `AGENT_CHANNELS` in `.env` names those in use, the usual one first; `scripts/setup.py` asks for each one's keys and
then has you answer with a number that only its screen shows, so that nobody else can be taken for you.

| name | what it needs | a yes here can let a change into the runtime | tried against the real service |
|---|---|---|---|
| `telegram` | a bot from @BotFather | yes, also by a button under the question | what it is built from is in daily use; this version, with the buttons, only against a stand-in |
| `discord` | a bot, and a server that you share with it | yes | no, only against a stand-in |
| `slack` | an app of your own in your workspace | yes | no, only against a stand-in |
| `matrix` | an account for the agent, a room with encryption off | yes | no, only against a stand-in |
| `signal` | [signal-cli](https://github.com/AsamK/signal-cli) beside the body, with a number for the agent | yes | no, only against a stand-in |
| `email` | a mailbox for the agent, never yours | no: whoever gets into the mailbox could write it | no, only against a stand-in |
| `page` | nothing: a passphrase that the setup makes | yes, and it shows every line that would change | yes, on this computer |

Who can read along: Telegram's, Discord's, Slack's and your mail provider's servers see what is written. So does the server
of a Matrix room without encryption, which is why a server of your own is the place for that one. Signal is encrypted from
end to end, up to signal-cli on your computer. The page never leaves the computer.

Only a private chat with the one person named in `.env` is listened to. Everybody else is ignored before anything of
theirs is fetched or kept. (signal-cli itself does fetch attachments that strangers send; the body never looks at them.)
Edits are not seen: correct yourself with a new message.

## Four words that the body answers itself

| | |
|---|---|
| `/stop` | ends what the agent is doing now, with every program that it started for it, and nothing starts by itself until `/go` |
| `/pause` | lets that finish; nothing starts by itself until `/go` |
| `/go` | as before; what was to be done in the meantime and still can be is done now |
| `/status` | what it is doing, what the day has used, what comes next, what waits for you |

No model is asked, so they work when it is stuck, away, or is the trouble itself. Write the word alone, on any channel (`!stop` where an app
keeps `/` for itself, as Slack does). In a pause you are still answered. From e-mail and from programs with the page's key, `/go` is not
taken: they can hold things up, and not set them going.

`AGENT_DAY_TOKENS` in `.env` makes such a pause by itself once the day has used that much, and ends it at midnight; you are told. It is looked
at between two breaths, so one that is running is not cut off. The setup asks for it where you pay by use.

## The page

`http://127.0.0.1:8377`, or `python scripts/talk.py` in a terminal. It needs no account, so it is where a new agent is usually met first.

| | |
|---|---|
| Chat | The whole conversation from every channel. On its first day the agent writes first |
| Proposals | Each with every line that it would change, and the button that approves it |
| Plan | The day's drives, what it wants to be woken for, the last breaths; pause and stop |
| Memory | What it remembers, to be looked through, corrected and erased |
| Skills | What it has learnt to do, how often each is opened; drafts to take, and what lies aside ([SKILLS.md](SKILLS.md)) |
| Settings | How it is and what went wrong lately; which model, how much it thinks, the limit for a day, which reminders it gets |

Keys, channels and whose word counts can't be set there, only with the setup. What you do set is noted in the day's log, where the agent sees it.

What the agent writes is shown with its emphasis, lists, tables and links, and nothing in it is taken as a part of the page. Beside a link stands the address that it really leads to.

It answers on this computer's own address only. That shuts out the network, and not the programs that run here; the agent's own
commands are among them. What keeps them out is the passphrase, of which the body keeps only a scrypt digest. You are signed in
for twelve hours, or until you close the tab; until then your browser holds the proof of it in its own files, which a program that
runs as you could read, so leave when you are done. A yes on the page counts for what stood above the button, and is refused if
anything of it has changed since. The page is
never the only place for something urgent: nobody may be looking at it, so what the agent says unasked goes to another
channel if there is one.

To reach it from your phone, put it behind something that signs you in and encrypts, such as Tailscale's `tailscale serve`,
and name the host that you then type in `AGENT_PAGE_HOSTS`. Don't forward the port on your router.

## Programs: a bridge, or something that calls the agent

The setup makes `AGENT_PAGE_KEY` when you say that programs will use it. With `Authorization: Bearer <key>`:

| call | what it does |
|---|---|
| `POST /api/say` with `{"text": "…"}` | a message to the agent |
| `POST /api/file`, the bytes, `X-Name: photo.jpg` | a file for it (up to 50 MB) |
| `GET /api/chat?heard=0&said=0&wait=1` | what was written since these two numbers, on every channel; it waits up to 25 seconds for something. Give back the `heard` and `said` of the last answer |
| `GET /api/file?key=s12` | a file that the agent sent, by the `key` of its message |
| `POST /event/<name>`, any text | wakes the agent: "something outside calls you", with each line of the text marked as not yours, and as nobody's instruction. Up to 20 can wait |

Text that comes with the key is read like a message, and no yes in it approves anything: a program can't prove whose words
it carries.

    curl -H "Authorization: Bearer $AGENT_PAGE_KEY" --data "The washing machine is done" http://127.0.0.1:8377/event/laundry

**WhatsApp, iMessage and others** have no door that a program on your computer could simply use, or forbid it. A bridge that you
run yourself can carry them: it gives what you write there to `/api/say`, and reads `/api/chat` for what to pass on (the rows
whose `who` is `agent` or `body`, and whose `on` is `Local page`). Check the service's terms first: WhatsApp closes accounts
that it finds in the hands of a program.

## To add a channel

One file in `body/channels/`, and its name in `NAMES` in `body/channels/__init__.py`. Subclass `Channel` (`body/channels/base.py`):

- `keys`, `settings`: what it needs. Keys must stand in `KEYS` in `body/paths.py` too; they lie in the file with the keys. Who
  Operator is on the service is a setting, so that only `.env` can say it.
- `_hear(mark)`: what has come since `mark`, oldest first, as `(the new mark, whatever the service gave)`. It may wait up to half a
  minute. Call `self.rest()` between looks at a service that doesn't say by itself when something comes. If the service gives
  each message only once, put it into a `Spool` first.
- `from_operator(raw)` and `read(raw)`: a `Heard`, or None when it isn't Operator's own. `text` is for their words only: what they
  forward goes into `passed_on`, what they point at into `about`. `order` has to grow along the chat and be comparable with what
  `_say` returns, because a yes counts only after the question; where you can't have that, or can't be sure who writes, set
  `approves = False`.
- `_say(piece, mark, answers)` and `_put(path, caption, kind)`: raise `Refused` when the service says no for good, `Busy(seconds)` when it
  wants you to wait, `Trouble` for the rest, and let `httpx`'s errors through. If a second try with the same `mark` can't arrive
  twice, set `once = True`.
- `how` and `asks`: what the setup says and asks.

`tests/test_channels.py` has a stand-in for each service to copy from.
