# Engines

An engine is the one file that knows a model program: how to run a turn, resume a session, hook in the guard and read errors. Everything else in the runtime is engine-agnostic.

| `AGENT_ENGINE` | Program | Status |
|---|---|---|
| `claude_code` | Claude Code | ✅ Passes the live check (Haiku 5.5, Sonnet 5.6) |
| `agy` | Google Antigravity CLI | ✅ Passes the live check (Gemini Helium, Hydrogen) |
| `direct` | None: a model API or a local server | 🧪 Passes all tests against a stand-in server, no real model yet |
| `codex` | OpenAI Codex CLI | 📝 Never run. Background jobs can't write summaries yet, because it reads files through a shell they may not use |
| `grok` | xAI Grok Build | 📝 Never run. Its hooks fail open, so a wrapper turns every failure into a refusal |
| `copilot` | GitHub Copilot CLI | 📝 Never run. Its JSON output is undocumented, so there are no token counts |
| `qwen` | Alibaba Qwen Code | 📝 Never run. The guard is installed through its system settings |
| `stub` | None | Scripted replies, no account or network |

Live checks ran on December 31, 2026 (`agy` 1.6.7).

**Not supported:** programs without a hook that can refuse a tool call, since there would be no guard. OpenCode needs a JavaScript plugin for that, and the Cursor CLI's hooks were reported unreliable on Windows.

## Switch engines

```bash
# 1. Set AGENT_ENGINE in .env (and AGENT_PROGRAM if it isn't on the path)
python scripts/configure.py       # 2. What is missing, and what this engine can't do
python scripts/check_engine.py    # 3. Try it for real in a throwaway home
                                  # 4. Restart the runtime
```

The home stays as it is. The open session closes, and the next one starts from the handoff and today's log.

## Direct API access

`direct` is the runtime's own agent loop, about a thousand lines in `body/direct/`. It works with any model that can call tools. Built in: two shells, files and images, file search, web page fetch, skills, MCP servers, and a read-only helper for long or untrusted text. Web search needs an MCP server.

| Setting | Value |
|---|---|
| `AGENT_API_PROVIDER` | `anthropic`, `openai`, `gemini`, `xai`, `openrouter`, `mistral`, `deepseek`, `moonshot`, `ollama`, `lmstudio`, `llamacpp`, `custom` |
| `AGENT_API_URL` | Server address, for `custom` or a non-default one |
| `AGENT_SELF_MODEL` | Model name, required |
| `AGENT_CONTEXT_TOKENS` | Context size, if the server doesn't report it |

The API key goes in the [key file](../SECURITY.md#where-the-keys-are). Local models need at least 64,000 tokens of context, and most servers default to far less:

```bash
OLLAMA_CONTEXT_LENGTH=64000 ollama serve
```

## What an engine must provide

| Requirement | If the program can't |
|---|---|
| Unattended turns, with the prompt on stdin | Not supported |
| Sessions that resume by id | Not supported |
| A hook that can refuse a tool call | `guards=False`, allowed only for `stub` |
| Distinct errors for usage limit, no network, signed out, lost session | Treated as an ordinary failure, dropped after three tries |
| A boot file it reads from the home | The runtime warns at startup |
| Local MCP servers | The agent loses memory, messaging and reminders |

Gaps the runtime covers, set in `Can` (`body/engines/base.py`):

| Flag | When false |
|---|---|
| `names_sessions` | The id comes from the first result |
| `hears` | New messages wait for the current run; during a scheduled task you get a "busy" line |
| `says_compacted` | A context that shrinks below 40% (from 50,000 tokens or more) counts as compacted |

## Hooks

`hooks/wire.py` translates each program's tool calls into one format, so the guard is written once. Three rules:

- **Judge only the tool call.** Some programs add your last message to the payload. Scanning it would block everything once you mention a protected file.
- **Refuse what can't be read.** That covers broken JSON, an empty command, an unparseable one, and anything still undecided after ten seconds.
- **Guard the guard.** Hook settings in the home are write-protected and compared before every run.

If a program never starts the hook, nothing here can help. Claude Code, Grok Build and Copilot let the call through in that case; the others are unknown.

## Several agents on one account

Some programs (`agy`, `codex`) load every MCP server from your user settings, so one agent could end up using another's memory. The guard therefore blocks any server that isn't in `config/mcp.json`. Allow extras by name in `AGENT_OTHER_SERVERS` (`*` for all). Claude Code is told to skip them, account connectors included. Register each agent's server in its home, not in your user settings.

## Write an engine

Start from `body/engines/codex.py`, the smallest.

1. Set the names, executable, models and `Can`.
2. List the program's wording for limits, network, service, sign-in and lost-session errors. Use real errors where you can.
3. `files()`: what the program reads to find the guard, hooks and MCP servers.
4. `turn()` and `clerk()`: a normal run and a background job. `Talk` in `base.py` handles the process.
5. `read_transcript()`: so the log shows what the agent did.
6. `others_servers` and `server_name`, if sessions inherit your MCP servers.
7. Tool names in `hooks/wire.py`. **An unknown tool that takes no command and doesn't look like a writer passes the guard**, so go through the full list.

Register the class in `NAMES` (`body/engines/__init__.py`), then run `python scripts/check_engine.py NAME`. It verifies that:

- a new session reads its boot file and a 13,000-character handoff in full;
- sessions resume, also with another model (`--other-model`);
- the guard blocks foreign MCP servers, protected files and the key file, and lets harmless writes through;
- MCP tools and skills work, and messages reach a running turn where supported;
- transcripts read back, and a lost session is told apart from other failures;
- a background job can write a summary but not a memory.
