"""Dense vectors for the memory index, kept in a cache that survives the nightly rebuild.

The nightly build deletes memory.db, so vectors live beside it in index/embeddings-<model>.db, keyed by the sha1 of
the chunk's text alone (identical text shares one vector). `refresh` embeds only the texts the cache has not seen, then
writes index/dense-<model>.npy (float16, one row per docs.id in id order) and dense-<model>-ids.npy for search.
Vectors are L2-normalised, so a dot product is the cosine.

Documents are embedded with no prompt; queries carry the model's own query prompt, chosen by the recall battery.
Models load from the local Hugging Face cache only: a breath never waits on the hub.
Search is exact (brute force) with filters applied as a mask, so a filtered query is never short.
Docs written after the last build get their vectors at the next search (`Dense.fresh`), some at a time.

A second model reads what the two rankings found, each passage together with the question, and puts the best on top
(`Dense.rerank`). It is slow without a graphics card, so there it runs only when it is asked for (AGENT_RERANK=1).
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")

MODELS = {
    "qwen3": ("Qwen/Qwen3-Embedding-0.6B",
              "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:"),
}
MODEL = "qwen3"
MAX_SEQ = 512
RERANKER = "Qwen/Qwen3-Reranker-0.6B"
RERANK_SEQ = 640
# What was looked at and measured, and nothing newer: a model is a download like any package
REVISIONS = {"Qwen/Qwen3-Embedding-0.6B": "97b0c614be4d77ee51c0cef4e5f07c00f9eb65b3", RERANKER: "e61197ed45024b0ed8a2d74b80b4d909f1255473"}
FRESH = 128              # texts since the build that one search may embed, newest first; on a processor a quarter of it


def cache_path(index_dir: Path, model: str = MODEL) -> Path:
    return index_dir / f"embeddings-{model}.db"


def matrix_paths(index_dir: Path, model: str = MODEL) -> tuple[Path, Path, Path]:
    """The matrix, its doc ids, and its stamp: the memory.db `built_at` the ids belong to. A full build renumbers
    every doc, so a matrix is only ever read against the build it was written for."""
    return (index_dir / f"dense-{model}.npy", index_dir / f"dense-{model}-ids.npy",
            index_dir / f"dense-{model}.stamp")


def built_at(conn: sqlite3.Connection) -> str | None:
    r = conn.execute("SELECT value FROM meta WHERE key='built_at'").fetchone()
    return r[0] if r else None


def read_stamp(index_dir: Path, model: str = MODEL) -> str | None:
    p = matrix_paths(index_dir, model)[2]
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def text_key(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


def fetch(log=print) -> None:
    """For the setup: the models into the local cache, since no breath ever asks for one. HF_HUB_OFFLINE=0 has to be set before this file is read."""
    import torch
    from huggingface_hub import snapshot_download
    for name in (MODELS[MODEL][0], *([RERANKER] if reranks("cuda" if torch.cuda.is_available() else "cpu") else [])):
        log(f"fetching {name}, about 1.2 GB unless it is here already …", flush=True)
        snapshot_download(name, revision=REVISIONS[name], allow_patterns=["*.json", "*.jinja", "*.txt", "*.safetensors"])


def load_model(model: str = MODEL, device: str | None = None):
    import torch
    from sentence_transformers import SentenceTransformer
    device = device or ("cuda" if torch.cuda.is_available() else "cpu")
    kw = {"model_kwargs": {"torch_dtype": torch.float16}} if device == "cuda" else {}
    m = SentenceTransformer(MODELS[model][0], device=device, revision=REVISIONS[MODELS[model][0]], **kw)
    m.max_seq_length = MAX_SEQ
    return _reads_once(m)


def _reads_once(m):
    """These models descend from ones that write, and keep what the next word would need: here only memory, and more than
    they take themselves."""
    for part in m.modules():
        if getattr(getattr(part, "config", None), "use_cache", False):
            part.config.use_cache = False
    return m


def _as_it_fits(run, size: int):
    """run(batch size), again with half of it while the graphics card has no room: others use it too."""
    while True:
        try:
            return run(size)
        except RuntimeError as e:             # torch's own error for this is one
            if "out of memory" not in str(e).lower() or size <= 1:
                raise
            size //= 2
            import torch
            torch.cuda.empty_cache()


def open_cache(index_dir: Path, model: str = MODEL) -> sqlite3.Connection:
    c = sqlite3.connect(str(cache_path(index_dir, model)))
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS vec(key TEXT PRIMARY KEY, v BLOB NOT NULL)")
    return c


def fill_cache(conn: sqlite3.Connection, index_dir: Path, model: str = MODEL, st_model=None, chunk: int = 2048,
               batch_size: int = 64, log=print) -> dict:
    """Embed every distinct docs.text the cache lacks. Longest first, so memory trouble shows at once. What is in no
    file any more leaves the cache as well: a vector tells much about its text."""
    import numpy as np
    cache = open_cache(index_dir, model)
    try:
        have = {r[0] for r in cache.execute("SELECT key FROM vec")}
        todo: dict[str, str] = {}
        there = set()
        for (text,) in conn.execute("SELECT DISTINCT text FROM docs"):
            k = text_key(text)
            there.add(k)
            if k not in have:
                todo[k] = text
        with cache:
            cache.executemany("DELETE FROM vec WHERE key=?", [(k,) for k in have - there])
        items = sorted(todo.items(), key=lambda kv: -len(kv[1]))
        log(f"{model}: {len(have)} cached, {len(items)} to embed")
        if not items:
            return {"cached": len(have), "embedded": 0, "seconds": 0.0}
        st_model = st_model or load_model(model)
        t0 = time.time()
        for i in range(0, len(items), chunk):
            part = items[i:i + chunk]
            vecs = _as_it_fits(lambda n: st_model.encode([t for _, t in part], batch_size=n, normalize_embeddings=True,
                                                         convert_to_numpy=True, show_progress_bar=False), batch_size).astype(np.float16)
            with cache:
                cache.executemany("INSERT OR REPLACE INTO vec(key, v) VALUES (?,?)",
                                  [(k, v.tobytes()) for (k, _), v in zip(part, vecs)])
            done = i + len(part)
            el = time.time() - t0
            log(f"{model}: {done}/{len(items)}  {done / el:.0f}/s  eta {(len(items) - done) / (done / el) / 60:.1f} min")
        return {"cached": len(have), "embedded": len(items), "seconds": round(time.time() - t0, 1)}
    finally:
        cache.close()


def write_matrix(conn: sqlite3.Connection, index_dir: Path, model: str = MODEL) -> int:
    """One row per doc, in id order, from the cache. Every doc must have a vector (fill_cache first)."""
    import numpy as np
    cache = open_cache(index_dir, model)
    try:
        vec = dict(cache.execute("SELECT key, v FROM vec"))
    finally:
        cache.close()
    rows = conn.execute("SELECT id, text FROM docs ORDER BY id").fetchall()
    missing = [r[0] for r in rows if text_key(r[1]) not in vec]
    if missing:
        raise RuntimeError(f"{len(missing)} docs have no vector in the {model} cache")
    M = np.frombuffer(b"".join(vec[text_key(r[1])] for r in rows), dtype=np.float16).reshape(len(rows), -1)
    mp, ip, sp = matrix_paths(index_dir, model)
    sp.unlink(missing_ok=True)              # no stamp, no search: the files below are briefly inconsistent
    np.save(ip, np.array([r[0] for r in rows], dtype=np.int64))
    np.save(mp, M)
    sp.write_text(built_at(conn) or "", encoding="utf-8")
    return len(rows)


def refresh(conn: sqlite3.Connection, index_dir: Path, model: str = MODEL, log=print) -> dict:
    out = fill_cache(conn, index_dir, model, log=log)
    out["rows"] = write_matrix(conn, index_dir, model)
    return out


class Dense:
    """The vectors and the query encoder, loaded once per process on the first search."""

    def __init__(self, index_dir: Path, model: str = MODEL, device: str | None = None):
        import numpy as np
        import torch
        mp, ip, _ = matrix_paths(index_dir, model)
        self.stamp = read_stamp(index_dir, model)
        self.ids = np.load(ip)
        M = np.load(mp)
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        # float16 on the GPU (23 ms a query); the CPU has no fast float16 matmul, so float32 there (82 ms)
        self.M = torch.from_numpy(M).to("cuda") if self.device == "cuda" else torch.from_numpy(M.astype(np.float32))
        self.prompt = MODELS[model][1]
        self.st = load_model(model, self.device)
        self.pos = {int(i): n for n, i in enumerate(self.ids)}
        self.index_dir, self.judge = index_dir, None
        self.built_to = int(self.ids[-1]) if len(self.ids) else 0

    def fresh(self, conn: sqlite3.Connection) -> int:
        """Vectors for what was written since the build: a day is otherwise found by its words only until its night."""
        import numpy as np
        import torch
        new = [r[0] for r in conn.execute("SELECT id FROM docs WHERE id > ? ORDER BY id DESC", (self.built_to,)) if r[0] not in self.pos]
        new = new[:FRESH if self.device == "cuda" else FRESH // 4]
        if not new:
            return 0
        rows = conn.execute("SELECT id, text FROM docs WHERE id IN (%s)" % ",".join("?" * len(new)), new).fetchall()
        vecs = _as_it_fits(lambda n: self.st.encode([r[1] for r in rows], batch_size=n, normalize_embeddings=True, convert_to_numpy=True,
                                                    show_progress_bar=False), 16)
        cache = open_cache(self.index_dir)                     # the night need not do them again
        try:
            with cache:
                cache.executemany("INSERT OR REPLACE INTO vec(key, v) VALUES (?,?)",
                                  [(text_key(r[1]), v.astype(np.float16).tobytes()) for r, v in zip(rows, vecs)])
        finally:
            cache.close()
        for r in rows:
            self.pos[int(r[0])] = len(self.pos)
        self.ids = np.concatenate([self.ids, np.array([r[0] for r in rows], dtype=np.int64)])
        self.M = torch.cat([self.M, torch.from_numpy(vecs).to(self.M.device, self.M.dtype)])
        return len(rows)

    def rerank(self, query: str, texts: list[str]) -> list[float] | None:
        """How well each text answers the query, higher is better. None: not on this computer, or not installed."""
        if not reranks(self.device):
            return None
        if self.judge is None:
            import torch
            from sentence_transformers import CrossEncoder
            kw = {"model_kwargs": {"torch_dtype": torch.float16}} if self.device == "cuda" else {}
            self.judge = _reads_once(CrossEncoder(RERANKER, device=self.device, max_length=RERANK_SEQ, revision=REVISIONS[RERANKER], **kw))
        return [float(s) for s in _as_it_fits(lambda n: self.judge.predict([(query, t) for t in texts], batch_size=n, show_progress_bar=False), 32)]

    def encode(self, query: str):
        return self.st.encode([query], prompt=self.prompt, normalize_embeddings=True, convert_to_tensor=True)[0]

    def rank(self, q, depth: int, allowed: set[int] | None = None, exclude: set[int] | None = None) -> list[int]:
        """Doc ids by cosine to the encoded query `q`, best first. `allowed` (doc ids) masks everything else out
        before ranking, and `exclude` masks those out, so a filter never leaves the list short."""
        import torch
        s = (self.M @ q.to(self.M.dtype).to(self.M.device)).float()
        if allowed is not None:
            keep = torch.zeros(len(self.ids), dtype=torch.bool)
            keep[[self.pos[i] for i in allowed if i in self.pos]] = True
            s[~keep.to(s.device)] = float("-inf")
        if exclude:
            idx = [self.pos[i] for i in exclude if i in self.pos]
            s[torch.tensor(idx, dtype=torch.long, device=s.device)] = float("-inf")
        n = int(torch.isfinite(s).sum())
        if n == 0:
            return []
        top = torch.topk(s, min(depth, n)).indices.cpu().numpy()
        return [int(self.ids[i]) for i in top]


def reranks(device: str) -> bool:
    from body import paths
    said = paths.get("AGENT_RERANK").strip().lower()
    return said not in ("0", "off", "no") if said else device == "cuda"


_DENSE: dict = {}
_FAILED = object()
_LOCK = threading.Lock()


def warm(index_dir: Path, db: Path, model: str = MODEL) -> None:
    """Load in the background, so a first search does not pay ~6 s of imports and loading (measured:
    torch+sentence-transformers 3.8 s, vectors+model 1.7 s, first CUDA query 0.3 s).
    NOT CALLED by the MCP server: on Windows this side-thread DLL load deadlocks against the stdio
    transport's thread starts and the server never answers `initialize` (see server.py, __main__)."""
    def run():
        try:
            c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            try:
                stamp = built_at(c)
            finally:
                c.close()
            get(index_dir, stamp, model)
        except Exception as e:  # noqa: BLE001
            print(f"embed: warm-up failed: {e!r}", file=sys.stderr)
    threading.Thread(target=run, name="embed-warm", daemon=True).start()


def any_dense() -> Dense | None:
    return next((d for d in _DENSE.values() if isinstance(d, Dense)), None)


REMOTE = None   # the MCP server sets a dense_client.Client here: its dense search runs in a worker process


def get(index_dir: Path, stamp: str | None, model: str = MODEL) -> Dense | None:
    if REMOTE is not None:
        return REMOTE.get(index_dir, stamp, model)
    with _LOCK:
        return _get(index_dir, stamp, model)


def _get(index_dir: Path, stamp: str | None, model: str = MODEL) -> Dense | None:
    """The process's Dense for the index build `stamp`, or None: vectors absent, written for another build (the
    nightly rebuild renumbers docs; a refresh may still be running), or failed to load. Search then stays lexical.
    A load failure is reported once to stderr and not retried for that build."""
    key = (str(index_dir), model)
    d = _DENSE.get(key)
    if d is not None and d is not _FAILED and d.stamp == stamp:
        return d
    if d is _FAILED and _DENSE.get(key + ("stamp",)) == stamp:
        return None
    if not stamp or read_stamp(index_dir, model) != stamp:
        return None
    try:
        _DENSE[key] = Dense(index_dir, model)
        return _DENSE[key]
    except Exception as e:  # noqa: BLE001
        print(f"embed: dense search unavailable, lexical only: {e!r}", file=sys.stderr)
        _DENSE[key], _DENSE[key + ("stamp",)] = _FAILED, stamp
        return None
