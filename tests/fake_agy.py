"""Stands in for Google's `agy` in the tests: reads the prompt on stdin and prints the events its --output-format
stream-json prints (agy 1.6.7). The scenario is the first argument, the rest is what the body passed."""
import json
import sys
import time

scenario, args = sys.argv[1], sys.argv[2:]
prompt = sys.stdin.buffer.read().decode("utf-8")
cid = args[args.index("--conversation") + 1] if "--conversation" in args else "c0nv-new"


def say(event: str, **body) -> None:
    print(json.dumps({"event": event, "conversation_id": cid, event: body}), flush=True)


def step(kind: str, state: str = "DONE", **body) -> None:
    say("step_update", step_index=1, step_type=kind, state=state, **body)


def end(status: str = "SUCCESS", code: int = 0, **body) -> None:
    say("result", conversation_id=cid, status=status, **{"response": "", "usage": {"input_tokens": 100, "output_tokens": 7,
                                                                                  "cache_read_tokens": 900}, **body})
    sys.exit(code)


if scenario == "gone":
    print(f'error: conversation "{cid}" not found', file=sys.stderr)
    end("ERROR", 1, error=f'conversation "{cid}" not found')
if scenario == "capped":
    end("ERROR", 1, error="RESOURCE_EXHAUSTED (429): quota exceeded. Resets at 5pm.")
if scenario == "offline":
    end("ERROR", 1, error="read tcp: wsarecv: An existing connection was forcibly closed by the remote host.")

say("init", model="gemini-test", cwd=".", tools=["run_command"])
step("user_input")
if scenario == "breaks_off":
    step("tool", tool_name="run_command", usage={"input_tokens": 10, "cache_read_tokens": 5})
    end("ERROR", 1, error="something broke")
if scenario == "hangs":
    step("agent_response", "ACTIVE", text_delta="...")
    time.sleep(60)
print("not json at all", flush=True)
step("tool", tool_name="run_command", tool_info={"name": "run_command", "output": "conversation x not found; usage limit; 429"},
     usage={"input_tokens": 1000, "cache_read_tokens": 0})
size = int(scenario) if scenario.isdigit() else 3000
step("agent_response", text_delta="hi", usage={"input_tokens": 200, "cache_read_tokens": size - 200})
end(response=f"heard {len(prompt)}: {prompt.splitlines()[-1][:80]}", finished_reason="stop")
