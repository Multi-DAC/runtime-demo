# Channels

All channels share one conversation. Write from anywhere, and the reply goes to the channel you used last. If a channel fails, the next one in the list takes over.

```bash
AGENT_CHANNELS=telegram,page     # in .env, default first
```

Setup asks for each channel's keys and has you confirm your identity with a number that only its screen shows.

| Channel | Needs | Can approve runtime changes | Tested |
|---|---|---|---|
| `telegram` | A bot from @BotFather | Yes, with buttons | 🧪 Stand-in; the code it comes from is in daily use |
| `discord` | A bot and a shared server | Yes | 🧪 Stand-in |
| `slack` | Your own app in your workspace | Yes | 🧪 Stand-in |
| `matrix` | An account and an unencrypted room | Yes | 🧪 Stand-in |
| `signal` | [signal-cli](https://github.com/AsamK/signal-cli) with its own number | Yes | 🧪 Stand-in |
| `email` | A mailbox of its own, never yours | No | 🧪 Stand-in |
| `page` | A passphrase | Yes, with a full diff | ✅ Live |

- **Only you are heard.** Messages from anyone else are dropped before anything is downloaded. (signal-cli itself does fetch strangers' attachments; the runtime never opens them.)
- **Who can read along:** the servers of Telegram, Discord, Slack, your mail provider and an unencrypted Matrix room. Signal is end-to-end encrypted up to your computer. The page never leaves it.
- **Edits aren't seen.** Send a correction as a new message.

## Commands

| Command | Effect |
|---|---|
| `/stop` | Ends the current run and everything it started. Nothing starts on its own until `/go` |
| `/pause` | Lets the current run finish, then the same |
| `/go` | Resumes and catches up on what is still due |
| `/status` | Current run, today's usage, what's next, what waits for you |
| `/show <id>` | Sends a proposal as a file, with every line it would change. A yes after it counts for exactly that |

They work without the model. Use `!stop` in apps that reserve `/`, such as Slack. A paused agent still answers you. Email and API clients can stop the agent but not resume it.

`AGENT_DAY_TOKENS` pauses the agent once the day's tokens are used and resumes at midnight. A run in progress isn't cut off.

## Web page

`http://127.0.0.1:8377`. No account needed.

| Tab | What's there |
|---|---|
| Chat | The whole conversation, from every channel |
| Proposals | Runtime changes as diffs, with an approve button |
| Plan | Today's schedule, reminders, recent runs, pause and stop |
| Memory | Browse, correct and erase |
| Skills | Usage, drafts and retired skills |
| Settings | Health, model, effort, daily limit, prompt aids, model exam |

Keys, channels and your identity can only be changed in the terminal setup.

The page listens on localhost only and asks for a passphrase, stored as a scrypt digest. You stay signed in for twelve hours or until you close the tab. Sign out when you're done, because other programs on your account could read the browser's files.

**From your phone:** put it behind something that signs you in and encrypts, such as `tailscale serve`, and add the host to `AGENT_PAGE_HOSTS`. Don't forward the port on your router.

## HTTP API

Setup creates `AGENT_PAGE_KEY` if you say programs will connect. Send it as `Authorization: Bearer <key>`.

| Call | Does |
|---|---|
| `POST /api/say` `{"text": "…"}` | Sends a message to the agent |
| `POST /api/file` with `X-Name: photo.jpg` | Sends a file, up to 50 MB |
| `GET /api/chat?heard=0&said=0&wait=1` | Long-polls for new messages; pass back the last `heard` and `said` |
| `GET /api/file?key=s12` | Downloads a file the agent sent |
| `POST /event/<name>` | Wakes the agent with outside text, marked as untrusted. Up to 20 can queue |

```bash
curl -H "Authorization: Bearer $AGENT_PAGE_KEY" \
  --data "The washing machine is done" http://127.0.0.1:8377/event/laundry
```

Nothing sent with the key can approve a change.

**WhatsApp, iMessage and others** have no safe local API. You can run your own bridge: send to `/api/say`, and relay rows from `/api/chat` whose `who` is `agent` or `body` and whose `on` is `Local page`. WhatsApp closes accounts it finds automated, so check the terms first.

## Write a channel

Add one file to `body/channels/`, subclass `Channel`, and register it in `NAMES` (`body/channels/__init__.py`).

| Member | What it does |
|---|---|
| `keys`, `settings` | What it needs. Keys also go in `KEYS` (`body/paths.py`). Your identity is a setting, so only `.env` can name you |
| `_hear(mark)` | Returns `(new mark, raw messages)`, oldest first. May wait up to half a minute; otherwise call `self.rest()` between polls. If messages are delivered only once, write them to a `Spool` first |
| `from_operator(raw)`, `read(raw)` | Return a `Heard`, or `None` if it isn't you. Your words go in `text`, forwards in `passed_on`, quotes in `about` |
| `_say(...)`, `_put(...)` | Send text and files. Raise `Refused`, `Busy(seconds)` or `Trouble`. Set `once = True` if a retry can't arrive twice |
| `how`, `asks` | What setup says and asks |

`order` must increase along the chat and be comparable with what `_say` returns, since an approval only counts after the question. If you can't guarantee that, or the sender's identity, set `approves = False`.

`tests/test_channels.py` has a stand-in for each service.
