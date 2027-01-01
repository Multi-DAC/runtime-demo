"""How well memory is found, on questions that others use too. Not one of the tests: it needs two downloads, and a graphics card to be quick.

    python tests/benchmark_recall.py FOLDER [--locomo 400] [--longmem 80] [--words]

FOLDER holds locomo10.json (github.com/snap-research/locomo, CC BY-NC 4.0) and longmemeval_s_cleaned.json
(huggingface.co/datasets/xiaowu0162/longmemeval-cleaned, MIT). One message is one row, as in the daily log, and each question is asked of its
own conversation only, through the same index.search that the agent's search_memory uses. What counts:

    LoCoMo          the messages that the data set names as evidence; questions with no answer are left out
    LongMemEval-S   the sessions that hold the answer, each counted once, at its best message

This is finding, not answering: no model reads what was found. The figures of other systems compare only where they count the same way."""
from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
DRAWS = 2000


def locomo(file: Path, n: int, rnd: random.Random) -> tuple[list, list]:
    rows, asked = [], []
    for i, x in enumerate(json.loads(file.read_text(encoding="utf-8"))):
        talk = x["conversation"]
        for k in sorted((k for k in talk if re.fullmatch(r"session_\d+", k)), key=lambda k: int(k[8:])):
            for m in talk[k]:
                seen = f" [shares a picture: {m['blip_caption']}]" if m.get("blip_caption") else ""
                rows.append((f"lo{i}", m["dia_id"], talk[k + "_date_time"], None, m["speaker"], f"{m['speaker']}: {m['text']}{seen}"))
        for q in x["qa"]:
            want = [e for s in q.get("evidence") or [] for e in re.findall(r"D\d+:\d+", s)]
            if q["category"] != 5 and want:
                asked.append(("LoCoMo", f"lo{i}", q["question"], set(want)))
    return rows, rnd.sample(asked, min(n, len(asked)))


def longmem(file: Path, n: int, rnd: random.Random, cut) -> tuple[list, list]:
    rows, asked = [], []
    all_ = [x for x in json.loads(file.read_text(encoding="utf-8")) if not x["question_id"].endswith("_abs")]
    for i, x in enumerate(rnd.sample(all_, min(n, len(all_)))):
        for sid, when, talk in zip(x["haystack_session_ids"], x["haystack_dates"], x["haystack_sessions"]):
            for j, m in enumerate(talk):
                who = "Operator" if m["role"] == "user" else "Agent"
                rows += [(f"lm{i}", f"{sid}#{j}.{z}", when, None, who, part) for z, part in enumerate(cut(f"{who}: {m['content']}")) if part.strip()]
        asked.append(("LongMemEval-S", f"lm{i}", x["question"], set(x["answer_session_ids"])))
    return rows, asked


def score(found: list[str], want: set[str]) -> dict[str, float]:
    hit = [u in want for u in dict.fromkeys(found)]
    best = sum(1 / math.log2(r + 2) for r in range(min(10, len(want))))
    return {"any@1": any(hit[:1]), "any@5": any(hit[:5]), "recall@5": sum(hit[:5]) / len(want), "all@5": sum(hit[:5]) == len(want),
            "recall@10": sum(hit[:10]) / len(want), "nDCG@10": sum(h / math.log2(r + 2) for r, h in enumerate(hit[:10])) / best}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--locomo", type=int, default=400)
    ap.add_argument("--longmem", type=int, default=80)
    ap.add_argument("--words", action="store_true", help="by words alone, without any model")
    ap.add_argument("--work", type=Path, help="keep the index here, so that the next run need not read all of it again")
    ap.add_argument("--share", type=float, default=0, help="of the graphics card's memory, at most (0.15)")
    a = ap.parse_args()
    work = (a.work or Path(tempfile.mkdtemp(prefix="recall-"))).resolve()
    os.environ.update(AGENT_HOME=str(work / "home"), AGENT_STATE_DIR=str(work / "state"), AGENT_ENV_FILE="none")
    sys.path.insert(0, str(RUNTIME))
    from memory_mcp import embed, index
    if a.share and not a.words:
        import torch
        torch.cuda.set_per_process_memory_fraction(a.share)
    rnd, t0 = random.Random(7), time.monotonic()
    rows, asked = [], []
    for name, n, read in (("locomo10.json", a.locomo, locomo), ("longmemeval_s_cleaned.json", a.longmem, lambda *x: longmem(*x, lambda t: index._split_long(t, index.ENTRY_MAX)))):
        if n and (a.folder / name).is_file():
            more = read(a.folder / name, n, rnd)
            rows, asked = rows + more[0], asked + more[1]
    index.TALKS += tuple({r[0] for r in rows})                # each conversation is a source of its own here
    conn = index.connect()
    with conn:
        for r in rows:
            index._insert(conn, *r, ref_in_hash=True)
        conn.execute("INSERT OR IGNORE INTO meta VALUES ('built_at', 'benchmark')")
    if not a.words:
        embed.refresh(conn, index.DB.parent)
    print(f"{len(rows):,} messages, {len(asked)} questions; ready after {time.monotonic() - t0:.0f} s", flush=True)
    judge, read = embed.Dense.rerank, []

    def rerank(self, *a):
        got = judge(self, *a)
        read.append(got is not None)
        return got
    embed.Dense.rerank = rerank
    got: dict[str, list[dict]] = {}
    took = []
    for which, source, question, want in asked:
        t = time.monotonic()
        found = [r["ref"] for r in index.search(question, k=40, sources=[source], conn=conn, mode="lexical" if a.words else "hybrid")]
        took.append(time.monotonic() - t)
        got.setdefault(which, []).append(score([f.split("#")[0] for f in found], want))
    for which, each in got.items():
        print(f"\n{which}, {len(each)} questions")
        for k in each[0]:
            v = [float(s[k]) for s in each]
            drawn = sorted(statistics.fmean(rnd.choices(v, k=len(v))) for _ in range(DRAWS))
            print(f"  {k:<10} {100 * statistics.fmean(v):5.1f}   (95%: {100 * drawn[DRAWS // 40]:.1f} to {100 * drawn[-DRAWS // 40]:.1f})")
    print(f"\nread again and ordered by the second model: {sum(read)} of {len(asked)}")
    print(f"{1000 * statistics.median(took):.0f} ms a question (median)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
