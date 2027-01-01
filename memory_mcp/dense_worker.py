"""The dense half of search, in its own process, so the MCP server never loads numpy, torch or CUDA.

Why a process: inside the server every placement of that load failed. On a side thread it deadlocked the stdio
transport; after mcp.run() it deadlocked on the stdin reader's ucrt lock; before mcp.run() it put
~9 s in front of `initialize` (median connect 0.6 s -> 9.3 s) and 30+ s on a cold start (CONNECT_TIMEOUT).
Here it loads on this process's own main thread while the server answers at once.

Started by dense_client.py with pipes for stdin and stdout (never the server's stdio), inside a kill-on-close job.
usage: dense_worker.py INDEX_DIR DB [LOG]. JSON lines:
  out, once:  {"ready": true, "load_s": ..., "device": ...}   or  {"ready": false, "error": ...}
  in:         {"id": n, "stamp": s, "query": q, "depth": d, "allowed": [...] | null, "exclude": [...] | null}
  out:        {"id": n, "ids": [...]}  |  {"id": n, "ids": null, "why": ...}  |  {"id": n, "error": ...}
  in:         {"id": n, "rerank": q, "texts": [...]}   out: {"id": n, "scores": [...] | null}   null: this computer doesn't
EOF on stdin (the server exited) ends the process. LOG gets one timestamped line per event, from this pid.
"""
from __future__ import annotations

import io
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"          # before anything imports huggingface_hub: a search never waits on the hub
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))

OUT = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", newline="\n", line_buffering=True)
IN = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
LOG = open(sys.argv[3], "a", encoding="utf-8") if len(sys.argv) > 3 else None
if LOG:
    sys.stderr = LOG                         # libraries' warnings land in the log, appended, never interleaved bytes
sys.stdout = sys.stderr                      # a library's print must never land in the protocol stream


def log(msg: str) -> None:
    if LOG:
        LOG.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()}: {msg}\n")
        LOG.flush()


def send(obj: dict) -> None:
    OUT.write(json.dumps(obj) + "\n")
    OUT.flush()


def current_stamp(db: Path) -> str | None:
    from memory_mcp import embed
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            return embed.built_at(c)
        finally:
            c.close()
    except sqlite3.Error:
        return None


def fresh(d, db: Path) -> None:
    try:
        c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            d.fresh(c)
        finally:
            c.close()
    except Exception as e:  # noqa: BLE001 — words still find them
        log(f"what was written since the build has no vectors yet: {e!r}")


def main() -> int:
    index_dir, db = Path(sys.argv[1]), Path(sys.argv[2])
    t0 = time.time()
    try:
        from memory_mcp import embed
        import torch
        import sentence_transformers  # noqa: F401
        device = "cuda" if torch.cuda.is_available() else "cpu"
        # load the vectors and the model now if this build has them, and run one real query so the first search
        # pays no first-kernel cost; otherwise the first request loads them
        d = embed.get(index_dir, current_stamp(db))
        if d is not None:
            d.rank(d.encode("warm-up"), 1)
        load_s = round(time.time() - t0, 2)
    except Exception as e:  # noqa: BLE001
        log(f"load failed: {e!r}")
        try:
            send({"ready": False, "error": repr(e)})
        except OSError:
            pass
        return 1
    log(f"ready in {load_s} s on {device}, vectors {'loaded for ' + d.stamp if d else 'not loaded'}")
    try:
        send({"ready": True, "load_s": load_s, "device": device})
    except OSError:                          # the server went away while we loaded (a short breath): just leave
        log("server gone before ready; exiting")
        return 0
    last: tuple[str, str | None, object] | None = None      # (query, stamp, encoded): the faded-doc reranks reuse it
    for line in IN:
        try:
            req = json.loads(line)
        except ValueError:
            continue
        rid = req.get("id")
        if "rerank" in req:
            try:
                scores = judge.rerank(req["rerank"], req["texts"]) if (judge := embed.any_dense()) else None
            except Exception as e:  # noqa: BLE001 — the search stands without it
                log(f"reranking failed, and is left: {e!r}")
                scores = None
            send({"id": rid, "scores": scores})
            continue
        try:
            d = embed.get(index_dir, req.get("stamp"))
            if d is None:
                why = ("the dense vectors are for another index build" if embed.read_stamp(index_dir) != req.get("stamp")
                       else "the dense model or vectors failed to load (see the dense-worker log)")
                send({"id": rid, "ids": None, "why": why})
                continue
            if last is None or last[0] != req["query"] or last[1] != d.stamp:
                fresh(d, db)
                last = (req["query"], d.stamp, d.encode(req["query"]))
            allowed = set(req["allowed"]) if req.get("allowed") is not None else None
            exclude = set(req["exclude"]) if req.get("exclude") else None
            send({"id": rid, "ids": d.rank(last[2], int(req["depth"]), allowed=allowed, exclude=exclude)})
        except OSError:
            break
        except Exception as e:  # noqa: BLE001
            log(f"request {rid} failed: {e!r}")
            try:
                send({"id": rid, "error": repr(e)})
            except OSError:
                break
    log("stdin closed; exiting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
