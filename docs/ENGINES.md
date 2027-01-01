# Engines

The body does not talk to a model itself. It talks to a coding agent's command-line program, and everything it knows about one such program is in one file in `body/engines/`. Where there is no program, `direct` takes its place. `AGENT_ENGINE` in `.env` chooses, and the setup sets it.

| Engine | Program | State |
|---|---|---|
| `claude_code` | Claude Code | The one the body was built on |
| `agy` | Google's Antigravity CLI (Gemini) | Passes `scripts/check_engine.py` |
| `codex` | OpenAI's Codex CLI | **Written from its documentation and never run.** One thing is known to be missing: it reads files through its shell, which a clerk may not use, so its clerks can't write summaries yet |
| `grok` | xAI's Grok Build | **Written from its documentation and public source, and never run.** Its hooks let a call through when they fail, so the guard is started by a small file that makes a refusal of every failure |
| `copilot` | GitHub's Copilot CLI | **Written from its documentation and never run.** Its JSON output isn't documented, so its plain text is taken: the reply, and nothing about tokens |
| `qwen` | Alibaba's Qwen Code | **Written from its documentation and public source, and never run.** It asks a person to approve a project's hooks, so its guard is in a file that it reads as its system settings |
| `direct` | none: a model's API, or a server on this computer | Passes the same tests as the others against a stand-in server that speaks both forms (OpenAI's chat completions and Anthropic's messages). **Not yet run with a real model** |
| `stub` | none | Replies by rule: runs the whole body with no account and no network |

What was measured: on 31 December 2026, `claude_code` (with Haiku 5.5 and Sonnet 5.6) and `agy` 1.6.7 (with Gemini Helium and Hydrogen, low effort) each passed every check below in a throwaway home. That shows the plumbing works. It says nothing about how well a given model does the agent's work.

Not on the list: OpenCode, where only a plugin in JavaScript can refuse a tool call; the Cursor CLI, whose hooks were reported to be unreliable on Windows; and any program without a hook that can refuse a tool call before it runs. Without that there is no guard.

## Without a program

`direct` is the body's own loop, about a thousand lines in `body/direct/`: it sends the conversation to a model, does what the model asks for with a small set of tools (two shells, files and pictures, search in files, one page of the web, the skills in the home, and the tool servers in `config/mcp.json`), and asks the same guard before each call. `Helper` puts a question to the same model in an empty conversation that can look and not act, and gives back only the answer: for long files, and for pages of strangers. It has no search of the web; a tool server can add one. What it doesn't need is a program that somebody else updates, and any model that can call tools will do.

| In `.env` | |
|---|---|
| `AGENT_API_PROVIDER` | `anthropic`, `openai`, `gemini`, `xai`, `openrouter`, `mistral`, `deepseek`, `moonshot`, `ollama`, `lmstudio`, `llamacpp`, or `custom` |
| `AGENT_API_URL` | The server's address, for `custom` or when it is not the usual one |
| `AGENT_SELF_MODEL` | The model's name. There is no usual one, so it must be set |
| `AGENT_CONTEXT_TOKENS` | What the model can hold, when the server doesn't say |

The key goes into the file with the keys ([SECURITY.md](../SECURITY.md)). A model on your own computer needs a context of 64,000 tokens or more, and most servers start with much less. For Ollama: `OLLAMA_CONTEXT_LENGTH=64000 ollama serve`.

## Changing engine

1. Set `AGENT_ENGINE` (and `AGENT_PROGRAM`, if the program is not on the path).
2. `python scripts/configure.py` says what is missing and what this engine can't do.
3. `python scripts/check_engine.py` tries it for real, in a throwaway home.
4. Restart the body.

The home does not change. The open session is closed, because no program can resume another's, and the next one opens with the orientation: the handoff, and what the daily log holds since. Session records of both programs go into the same memory.

## What an engine must give the body

| It needs | Why | If the program can't |
|---|---|---|
| One turn without a person at the keyboard, prompt on stdin | Windows allows about 32,000 characters on a command line | It can't be an engine |
| A session that can be resumed by id | A day is one session | It can't be an engine |
| A hook that can refuse a tool call before it runs | The guard | Say `guards=False`; the body then runs unguarded, so only the stub does |
| Errors that can be told apart: a usage limit, no network, signed out, session gone | Each has a different answer: another mind, waiting, telling Operator, a new session | Everything counts as an ordinary failure, and is given up after three tries |
| A boot file it reads by itself in the home (`AGENTS.md`, or one that points there) | Who the agent is | The body says so at its start |
| Local tool servers over MCP | Memory, messages, wake-ups | The agent has none of those tools |

And what the body makes up for (`Can` in `body/engines/base.py`):

| Flag | When it is false |
|---|---|
| `names_sessions` | The id is taken from the first turn's result |
| `hears` | A message that comes during a breath waits for its end. If the breath is a drive, Operator gets one line saying so |
| `says_compacted` | A context that shrank to under 40% of what it was (from 50,000 tokens or more) counts as compacted, and the next prompt opens with the short orientation |

The body puts the opening orientation into the first prompt itself instead of using a session-start hook. Claude Code passes on only 10,000 characters of a hook's text; of anything longer the mind sees a short preview. The hook is still used for sessions opened at the terminal and after a compaction.

## Two agents under one user

Some programs give every session the tool servers in the user's own settings, and can't be told not to (`agy` and `codex` here). If another agent keeps its memory server there, this one has that agent's memory, messages and session at hand, under the same tool names as its own. It needs no ill will to use them: a mind asks for `rotate_session`, its own server did not start, and it takes the one it finds, which closes the other agent's session.

So the guard refuses every tool server that is not in `config/mcp.json` (`others_servers` in the engine). `AGENT_OTHER_SERVERS` lets some in by name, or all with `*`, and `scripts/configure.py` lists the ones it would refuse. In your own setup, register an agent's server in its home and not in the user's settings.

Claude Code can leave the others out, and is told to. That goes for the connectors of the account too (mail, calendar, files): an agent that reads strangers' text should have them only because somebody chose so. Name them in `AGENT_OTHER_SERVERS` to let them in. A clerk's session never gets any.

## The hooks

`hooks/wire.py` turns what a program sends into one `Call` (which tool, which command in which shell, which files) and turns the answer back into what that program expects. The guard, the clerks' guard and the log hooks are written once, against `Call`.

Three rules, each learned from a mistake:

- **Judge the tool call and nothing else in the payload.** One program includes the user's last message. A guard that searches the whole payload refuses everything as soon as someone mentions a protected file.
- **What can't be read is refused**, in both dialects at once: a payload that isn't JSON, a shell call with no command, a command the reader fails on.
- **The files that name the guard are guarded.** Part of an engine's hook settings lies in the agent's own home. The guard refuses writes to them, and the body compares them before every breath and writes them again if they differ.

What the guard is not: a wall. It reads commands well enough to stop a mistake. A script that is written to a file and then run, a program that deletes on its own, or code run in a notebook gets past it. [SECURITY.md](../SECURITY.md) says what follows from that.

What a program does when the guard fails differs. A guard that crashes or can't read a call answers with a refusal by itself, on every engine, and one that isn't done after ten seconds refuses too. But nothing here helps when a program never starts its hook, or stops waiting for it. Claude Code, Grok Build and Copilot then let the call through; what the others do isn't known.

When a time limit ends a breath, the program is ended and what it had started goes on, as a job the agent set going on purpose must.

## Writing one

Copy `body/engines/codex.py`, the smallest. Fill in:

1. The names, the executable, the minds, and `Can`.
2. The words the program uses for a limit, a dead network, a failing service, a lost sign-in and a missing session. Take them from real errors where you can. They are matched only against the program's own error text, never against a transcript.
3. `files()`: what the program reads to know the guard, the hooks and the tool servers.
4. `turn()` and `clerk()`. `Talk` in `base.py` runs the program, streams its lines and notes its process id.
5. `read_transcript()`, if the record is to show what the agent did and not only what it answered.
6. `others_servers` and `server_name`, if its sessions get the user's own tool servers too.
7. The tool names, in `hooks/wire.py`: which are shells, which write files. A tool that isn't listed is still judged if it takes a command, or if its name says it writes and it names a file. **Any other unknown tool passes the guard**, so go through the program's whole list.

Add the class to `NAMES` in `body/engines/__init__.py`, then run `scripts/check_engine.py NAME`. It checks that:

- a new session knows its boot file and a 13,000-character handoff, whole, and has an id;
- the next breath resumes it, and still does when another mind takes over (`--other-mind`);
- the guard refuses a tool server that is not the body's (a harmless one, made for the test), and if it doesn't, everything stops there;
- the guard refuses a protected file, by file tool and by shell, and lets a harmless write through;
- the file with the body's keys can't be read, and a settings file in the home can't switch the guard off (where the engine names one that might);
- the body's tools answer, and a skill in the home is found;
- a message reaches a running breath, where the engine says it can;
- the transcript can be read back;
- a session that is gone is told from any other failure;
- a clerk can write a summary and not a memory.
