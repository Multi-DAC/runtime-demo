# Side work

The agent does one thing at a time, so it never makes two promises at once. Long work would then hold up your messages, and nobody would check the agent's work but the agent. Both can go to a separate session.

| | Side job | Second look |
|---|---|---|
| For | Long work that can be handed over whole | Work the agent is about to call done |
| Gets | The task and copies of the files it names | What you asked for, what the agent claims, the files and the evidence |
| Doesn't get | The agent's memory, messages, keys or tools | The same, plus the agent's reasoning |
| Can write | In its own folder | Nothing |
| Time | 60 minutes unless told otherwise, 8 hours at most | 20 minutes |
| At once | 2 (`AGENT_SIDE_JOBS`) | 1 |

The agent starts them with its tools `side_job` and `second_look`. You only need to ask: "do that on the side" or "have somebody look over it first".

## What happens

1. The runtime copies the named files into a new, empty folder. Key files, `private/` and the whole home are refused.
2. A separate session works there, as its own process. The agent goes on with other things.
3. New and changed files come back to `work/side/<id>/`, next to `REPORT.md`. Nothing that exists is overwritten, and files that a model program would read as instructions stay behind.
4. The agent is woken, reads the report and checks it.

`/stop` ends side jobs too. `/status`, the web page and `python scripts/side.py` list them. While the agent is paused or its daily limit is reached, no side job starts. Their tokens count toward the limit.

## Web access

Off unless the agent asks for it per job. A job with web access can send out what it was given, so the agent is told to keep private files away from it. Its report is marked as information, not instructions.

## Commands

A side job can read and write files. To run commands it needs a sandbox, where a command sees its folder, the system's programs and nothing else, and has no network. The runtime tries these in order and uses the first that really keeps a file outside hidden:

| Sandbox | System | Setup |
|---|---|---|
| `bubblewrap` | Linux | `sudo apt install bubblewrap` or your system's equivalent |
| `wsl` | Windows | Run the line above inside WSL |
| `sandbox-exec` | macOS | Built in |
| `docker`, `podman` | Any | `docker pull python:3.12-slim`, or name another image in `AGENT_SANDBOX_IMAGE` |

Without one, side jobs still read, write and search the web, but run nothing. Commands also need the engine `claude_code` or `direct`. Set `AGENT_SANDBOX` to pick a sandbox, or to `none` to forbid commands.

> [!NOTE]
> The sandbox holds the commands, and the guard holds the session's own file tools. Only Docker and Podman also limit memory and the number of processes.

## Limits

- A second look is another opinion by the same model. It can miss what the agent missed.
- A side job can't ask anything. A vague task gives a vague result.
- Engines without a guard can't run either.
