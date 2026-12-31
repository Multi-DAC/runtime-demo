"""A stand-in for `claude -p` with stream-json in and out, for tests/test_body.py: no model, no network.

    fake_claude.py SCENARIO [the CLI's own arguments, ignored]

Its events have the shape the real CLI 2.1.353 printed (the echo of a user message comes when the mind
reads it, carrying the uuid it was sent with)."""
import json
import os
import sys
import threading

scenario = sys.argv[1]
MIND = "claude-opus-5-6"
GIVE_UP_S = 90     # a test whose second message never comes must fail and say so, not hang; a busy machine is slow


def give_up():
    sys.stderr.write(f"fake_claude {scenario}: waited {GIVE_UP_S}s for a message nobody handed over\n")
    sys.stderr.flush()
    os._exit(3)


timer = threading.Timer(GIVE_UP_S, give_up)
timer.daemon = True
timer.start()


def out(**ev):
    sys.stdout.write(json.dumps(ev) + "\n")
    sys.stdout.flush()


def hear():
    """The next message on stdin, or None once it is closed."""
    line = sys.stdin.readline()
    return json.loads(line) if line.strip() else None


def echo(m):
    out(type="user", uuid=m["uuid"], isReplay=True, message=m["message"])


def says(text, mind=MIND):
    out(type="assistant", message={"model": mind, "content": [{"type": "text", "text": text}]})


def tool(name, tid, result, is_error=False, parent=None):
    out(type="assistant", parent_tool_use_id=parent,
        message={"model": MIND, "content": [{"type": "tool_use", "id": tid, "name": name, "input": {}}]})
    out(type="user", parent_tool_use_id=parent,
        message={"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": is_error,
                              "content": [{"type": "text", "text": result}]}]})


def result(text, **kw):
    out(**{"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": "s", "num_turns": 1,
           "total_cost_usd": 1.0, "usage": {"output_tokens": 5}, **kw})


SEND = "mcp__agent__send_telegram"
if scenario == "badflag":
    sys.exit("error: unknown option '--replay-user-messages'")
if scenario == "missing":
    result(None, subtype="error_during_execution", is_error=True, errors=["No conversation found with session ID: x"])
    sys.exit("No conversation found with session ID: x")
if scenario == "in_use":
    sys.exit("Error: Session ID 9b764e71-17a8-46ae-b314-dfcad28ee591 is already in use.")

first = hear()
out(type="system", subtype="init")
echo(first)
# as CLI 2.1.352 printed it in every breath, just after the mind's first answer
out(type="rate_limit_event", rate_limit_info={
    "status": "allowed", "resetsAt": 1798596000, "rateLimitType": "seven_day",
    "unifiedWindows": {"seven_day": {"utilization": 0.07, "resetsAt": 1798596000, "status": "allowed"}}})
if scenario == "quiet":            # nothing arrives; the words "usage limit" pass through a tool result
    tool("Read", "t1", "Claude usage limit reached. No conversation found with session ID x. already in use")
    result("done")
elif scenario == "background":     # the reply, then a job's end opens another turn
    result("the reply")
    result("the job ended")
elif scenario == "switched":
    says("a"), says("b", "claude-opus-5-5"), result("b")
elif scenario == "dies":           # begun, then gone with no result
    says("a")
    sys.exit("something broke")
elif scenario == "cap_after_reply":
    result("the reply")
    result("You've hit your limit · resets 3am", is_error=True)
elif scenario == "lingers":        # it has said everything, closed its output, and does not exit
    result("the finished answer")
    os.close(1), os.close(2)
    timer.cancel()
    threading.Event().wait(20)
    os._exit(0)
elif scenario == "offline_midway":  # work was done, then the network went
    tool("Bash", "t1", "posted")
    result("API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)", is_error=True)
    sys.exit(1)
elif scenario == "mcp_signed_out":  # the breath's own failure, beside a tool server's complaint on stderr
    sys.stderr.write('MCP server "mail": Failed to authenticate\n')
    result("Prompt is too long", is_error=True)
    sys.exit(1)
elif scenario == "offline":        # the network went before anything was written
    result("API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)", is_error=True)
    sys.exit(1)
elif scenario == "late":           # the second message is written after the last word and before the result
    says("ONE")
    second = hear()
    result("ONE"), echo(second), says("TWO"), result("TWO")
else:
    if scenario == "sent_before":
        tool(SEND, "t0", "Sent (1 message(s)).")
    second = hear()
    if second is None:
        sys.exit("the test sent no second message")
    if scenario != "never_read":
        echo(second)
    if scenario == "answers":
        tool(SEND, "t2", "Sent (1 message(s)).")
    elif scenario == "voice_fails":
        tool(SEND, "t2", "Sent (1 message(s) (voice failed: could not reach the speech service)).")
    elif scenario == "send_fails":
        tool(SEND, "t2", "NOT sent: gave up after retries")
    elif scenario == "subagent_sends":
        tool(SEND, "t2", "Sent (1 message(s)).", parent="t9")
    elif scenario == "answers_then_cap":
        tool(SEND, "t2", "Sent (1 message(s)).")
    if scenario in ("cap", "answers_then_cap"):
        result("You've hit your limit · resets 3am (UTC)", is_error=True)
        sys.exit(1)
    says("done"), result("heard: " + second["message"]["content"][0]["text"].split("\n")[2])
