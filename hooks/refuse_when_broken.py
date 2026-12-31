"""Imported first by the two guards. A guard that breaks must refuse: Python ends with exit code 1, and that several CLIs take
for "go on"."""
import json
import os
import sys
from pathlib import Path


def _refuse(kind, e, trace) -> None:
    why = f"BLOCKED: the guard broke ({kind.__name__}: {str(e)[:200]}), so nothing runs until Operator has seen to it"
    print(json.dumps({"decision": "deny", "reason": why}), flush=True)
    print(why, file=sys.stderr, flush=True)
    os._exit(2)


if Path(getattr(sys.modules["__main__"], "__file__", None) or ".").resolve().parent == Path(__file__).resolve().parent:
    sys.excepthook = _refuse               # only where the guard is the program, not where a test imports it
