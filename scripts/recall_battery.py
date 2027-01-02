"""Score the memory index against Agent's recall battery (memory/recall-battery/battery.json).

Each entry: {"id", "category", "question", "expect": {"text_contains" | "ref_contains" | "date"},
             optional "as_of", "sources" (comma list), "k"}
Prints recall@1/5/10 overall and per category, and lists the misses.

    python scripts/recall_battery.py [battery.json] [--sources daily,telegram]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

RUNTIME = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RUNTIME))
sys.stdout.reconfigure(encoding="utf-8")

from memory_mcp import index  # noqa: E402


def hit(row: dict, expect: dict, conn) -> bool:
    if "ref_contains" in expect and expect["ref_contains"].lower() in (row["ref"] or "").lower():
        return True
    if "date" in expect and row["date"] == expect["date"]:
        return True
    if "text_contains" in expect:
        full = conn.execute("SELECT text FROM docs WHERE id=?", (row["id"],)).fetchone()
        if full and expect["text_contains"].lower() in full[0].lower():
            return True
    return False


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only_sources = None
    if "--sources" in sys.argv:
        only_sources = sys.argv[sys.argv.index("--sources") + 1].split(",")
    path = Path(args[0]) if args else index.HOME / "memory" / "recall-battery" / "battery.json"
    if not path.exists():
        print(f"No battery at {path}. Copy battery.example.json to battery.json and write your questions.")
        return 1
    battery = json.loads(path.read_text(encoding="utf-8"))
    conn = index.connect()
    ranks: dict[str, int | None] = {}
    by_cat: dict[str, list[int | None]] = defaultdict(list)
    for q in battery:
        k = int(q.get("k", 10))
        srcs = only_sources or ([s.strip() for s in q["sources"].split(",")] if q.get("sources") else None)
        rows = index.search(q["question"], k=k, sources=srcs, as_of=q.get("as_of"), conn=conn)
        rank = next((i + 1 for i, r in enumerate(rows) if hit(r, q.get("expect", {}), conn)), None)
        ranks[q["id"]] = rank
        by_cat[q.get("category", "uncategorised")].append(rank)
    conn.close()

    def recall(rs, n):
        return sum(1 for r in rs if r and r <= n) / max(1, len(rs))

    allr = list(ranks.values())
    print(f"{len(allr)} questions · recall@1 {recall(allr, 1):.2f} · @5 {recall(allr, 5):.2f} · @10 {recall(allr, 10):.2f}")
    for cat, rs in sorted(by_cat.items()):
        print(f"  {cat:<24} n={len(rs):<3} @1 {recall(rs, 1):.2f}  @5 {recall(rs, 5):.2f}  @10 {recall(rs, 10):.2f}")
    misses = [q for q in battery if not ranks[q["id"]]]
    if misses:
        print(f"\n{len(misses)} misses:")
        for q in misses:
            print(f"  {q['id']} [{q.get('category', '?')}] {q['question']!r} expected {q.get('expect')}")
    return 0


if __name__ == "__main__":
    if sys.argv[1:] in (["-h"], ["--help"]):
        sys.exit(print(__doc__))
    sys.exit(main())
