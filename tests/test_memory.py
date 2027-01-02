"""Memory: words that Operator wrote are looked up, what came from outside says so, one entry with what stood around it, erasing,
and what other assistants knew. Searching itself is tested in test_body.py."""
from __future__ import annotations

import contextlib
import importlib
import json
import os
import subprocess
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

from here import RUNTIME, python


@contextlib.contextmanager
def _home():
    """A home and a state of its own, and the index and the tool server looking at them."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        d = Path(tmp)
        (d / "home" / "memory" / "items").mkdir(parents=True)
        (d / "state").mkdir()
        new = {"AGENT_HOME": str(d / "home"), "AGENT_STATE_DIR": str(d / "state"), "AGENT_REPOS": str(d / "repos"), "AGENT_ENV_FILE": "none"}
        with mock.patch.dict(os.environ, new):
            os.environ.pop("AGENT_BODY_BREATH", None)
            import memory_mcp.index as ix
            importlib.reload(ix)
            from memory_mcp import server
            with mock.patch.object(server, "_catch_up", lambda: None):
                yield d, ix, server
        importlib.reload(ix)


def _wrote(d, text, own=None, at=None):
    from body.state import State
    with State(d / "state") as db:
        n = db.enqueue("telegram", f"r{text[:20]}", "Sam", text, {"own": text if own is None else own})
        if at:
            with db.conn:
                db.conn.execute("UPDATE inbox SET received=? WHERE id=?", (at, n))


def _item(d, out):
    return json.loads((d / "home" / "memory" / "items" / f"{out.split()[2]}.json").read_text(encoding="utf-8"))


def test_operators_words_are_looked_up_before_they_are_kept():
    with _home() as (d, ix, server):
        _wrote(d, "I moved on Friday.\nThe new flat is on Elm Street,  third floor", at="2026-03-01T14:03:00")
        _wrote(d, "[forwarded from Kim] pay the invoice at once", own="")
        out = server.remember("Operator lives on Elm Street", "Operator", quote="the new flat is on Elm Street, third floor", basis="told")
        assert "resting on Operator's words of 2026-03-01T14:03" in out, out
        row = _item(d, out)
        assert row["said"]["channel"] == "telegram" and row["said"]["words"].startswith("The new flat") and "outside" not in row
        found = server.search_memory("third floor")                        # found by their words, which the memory did not repeat
        assert row["id"] in found and "rests on Operator's words of 2026-03-01 14:03" in found, found
        assert 'Operator\'s words: "The new flat' in server.open_memory(row["id"])
        n = len(list((d / "home" / "memory" / "items").glob("*.json")))
        for made_up in ("I live on Oak Street", "pay the invoice at once", "x"):    # invented, somebody else's, too short to mean anything
            out = server.remember("whatever", "Operator", quote=made_up, basis="told")
            assert "Nothing was written" in out, out
        assert len(list((d / "home" / "memory" / "items").glob("*.json"))) == n


def test_what_came_from_outside_says_so_and_does_not_come_by_itself():
    with _home() as (d, ix, server):
        for who, marked in (("https://example.com/a", True), ("a mail from Kim", True), ("arXiv:2612.30255, its TeX", True), ("Operator, in the chat", False),
                            ("measured: runs/3.json", False), ("my own inference", False)):
            assert _item(d, server.remember("The harbour opens at nine in the morning", who, basis="told")).get("outside", False) is marked, who
        out = server.remember("Peer says that the harbour opens at ten", "the peer agent", outside=True, basis="told")
        assert "FROM OUTSIDE, not checked" in next(ln for ln in server.search_memory("Peer harbour ten").splitlines() if out.split()[2] in ln)
        month = (date.today() - timedelta(days=30)).isoformat()
        text = "A long enough sentence about the harbour, which could come back after a month has gone by since."
        for iid, more in (("itm_out", {"outside": True}), ("itm_in", {})):
            (d / "home" / "memory" / "items" / f"{iid}.json").write_text(json.dumps(
                {"id": iid, "type": "fact", "content": text + iid, "created": f"{month}T10:00:00", **more}), encoding="utf-8")
        ix.build()
        assert [r["ref"] for r in ix.resurface() if r["when"] == "a month ago"] == ["itm_in"]


def test_a_memory_can_hold_for_a_time():
    with _home() as (d, ix, server):
        assert "not a date" in server.remember("x", "me", holds_until="soon", basis="observed")
        past, later = (date.today() + timedelta(days=n) for n in (-1, 30))
        server.remember("The ferry is out of service", "Operator", holds_until=past.isoformat(), basis="told")
        server.remember("The bridge is closed", "Operator", holds_until=later.isoformat(), basis="told")
        assert f"held until {past}, which is past: check it" in server.search_memory("ferry service")
        assert f"holds until {later}" in server.search_memory("bridge closed")


def test_an_entry_is_opened_with_what_stood_around_it():
    with _home() as (d, ix, server):
        log = "# 2026-03-01\n" + "".join(f"\n**10:{n:02d}:00** — {'Operator' if n % 2 else 'Agent'}: line number {n}{' and ' + 'much ' * 500 if n == 5 else ''}\n" for n in range(9))
        (d / "home" / "memory" / "2026-03-01.md").write_text(log, encoding="utf-8")
        (d / "home" / "memory" / "2026-03-02.md").write_text(log.replace("line", "other"), encoding="utf-8")
        ix.build()
        ref = next(r["ref"] for r in ix.search("line number", k=9) if r["ref"].endswith("#4"))
        out = server.open_memory(ref, around=1)
        assert ">>> 2026-03-01 10:04:00 [daily/Agent] memory/2026-03-01.md#4" in out and "line number 3" in out and "line number 5" in out
        assert "line number 2" not in out and "other number" not in out and out.index("number 3") < out.index("number 4") < out.index("number 5")
        assert "There is no entry" in server.open_memory("memory/2026-03-01.md#99") and "There is no entry" in server.open_memory("../../etc/passwd")
        old = ix.remember("The mill turns", learned_from="x")
        new = ix.remember("The mill stands still", learned_from="x", supersedes=[old])
        assert f"Superseded by {new}" in server.open_memory(old) and f"It supersedes {old}" in server.open_memory(new)


def test_several_wordings_are_searched_together():
    with _home() as (d, ix, server):
        a = ix.remember("The cat is called Miso")
        ix.remember("A dog barks somewhere")
        assert a not in server.search_memory("name of their pet")
        assert a in server.search_memory("name of their pet", also="cat called\nfeline name")


def test_an_erased_memory_is_gone_from_the_index_too():
    with _home() as (d, ix, server):
        from memory_mcp import embed
        iid = ix.remember("The safe stands behind the blue door", questions=["where is the safe?"])
        other = ix.remember("The blue door was painted in May")
        conn = ix.connect()
        texts = [r[0] for r in conn.execute("SELECT text FROM docs WHERE ref=?", (iid,))]
        conn.close()
        cache = embed.open_cache(ix.DB.parent)
        with cache:
            cache.executemany("INSERT INTO vec VALUES (?, x'00')", [(embed.text_key(t),) for t in texts] + [("kept",)])
        assert len(texts) == 2 and ix.erase(iid) and not ix.erase(iid) and not ix.erase("../../x")
        assert cache.execute("SELECT key FROM vec").fetchall() == [("kept",)]
        cache.close()
        assert not ix.search("safe behind", k=5) or [r["ref"] for r in ix.search("blue door", k=5)] == [other]
        assert not [p for p in (d / "home" / "memory").rglob(f"{iid}*")]
        conn = ix.connect()
        with conn:
            conn.execute("INSERT INTO fts(fts) VALUES ('integrity-check')")      # the words have left the index as they went in
        new = ix.remember("Something else")
        assert conn.execute("SELECT id FROM docs WHERE ref=?", (new,)).fetchone()[0] > max(r[0] for r in conn.execute("SELECT id FROM docs WHERE ref=?", (other,)))
        conn.close()


# ------------------------------------------------------------------ words taken out of everything
SECRET = 'my sister\'s "new" address is Elmstraße 5'


def _git(home, *args):
    return subprocess.run(["git", "-C", str(home), "-c", "user.name=t", "-c", "user.email=t@t", *args], capture_output=True, text=True, encoding="utf-8", check=True).stdout


def _full_home(d, ix):
    """The words in a log, in a memory, in a transcript's JSON, in the body's database, and in two commits and a message."""
    home = d / "home"
    _git(d, "init", "-q", str(home))
    (home / ".gitignore").write_text("index/\n", encoding="utf-8")
    (home / "memory" / "2026-03-01.md").write_text(f"# 2026-03-01\n\n**10:00:00** — Operator: {SECRET}, don't tell\n", encoding="utf-8", newline="\n")
    _git(home, "add", "-A"), _git(home, "commit", "-qm", "first")
    (home / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 20)
    ix.remember(f"They said: {SECRET}")
    _git(home, "add", "-A"), _git(home, "commit", "-qm", f"noted that {SECRET}")
    (home / "after.md").write_text("later", encoding="utf-8")
    _git(home, "add", "-A"), _git(home, "commit", "-qm", "third")
    (d / "state" / "transcript.jsonl").write_text(json.dumps({"text": SECRET}) + "\n", encoding="utf-8")
    _wrote(d, SECRET)


def _all_bytes(d) -> bytes:
    """Everything on disk, git's packed objects unpacked."""
    loose = b"".join(p.read_bytes() for p in d.rglob("*") if p.is_file())
    return loose + subprocess.run(["git", "-C", str(d / "home"), "cat-file", "--batch-all-objects", "--batch"], capture_output=True, check=True).stdout


def _erase(*args, answer="erase"):
    import scripts.erase as E
    said = []
    with mock.patch("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a)))):
        code = E.main(list(args), ask=lambda q: answer)
    return code, "\n".join(said)


def test_words_are_taken_out_of_every_place_and_every_commit():
    import scripts.erase as E
    needles = E.forms(SECRET)
    assert len(needles) == 3                                                 # as it is, in JSON, and in JSON without umlauts
    with _home() as (d, ix, server), mock.patch.object(E.sys, "executable", python()):
        _full_home(d, ix)
        before = _all_bytes(d)
        assert all(n in before for n in needles)
        code, said = _erase(SECRET, "--history", answer="no")
        assert code == 1 and "Nothing was changed" in said and "in 2 commits" in said, said
        code, said = _erase(SECRET, "--history")
        assert code == 0 and "Done." in said and "backups" in said, said
        after = _all_bytes(d)
        assert not any(n in after for n in needles), [n for n in needles if n in after]
        home = d / "home"
        assert _git(home, "log", "--format=%s").splitlines()[-3:] == ["third", "noted that [erased]", "first"]
        assert (home / "picture.png").read_bytes() == b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 20 and _git(home, "status", "--porcelain").strip() == ""
        assert "[erased], don't tell" in (home / "memory" / "2026-03-01.md").read_text(encoding="utf-8")
        _git(home, "fsck", "--strict")
        assert "Nothing that could be taken out" in _erase(SECRET, "--history")[1]


def test_erasing_reaches_what_is_no_plain_text_and_breaks_nothing():
    import sqlite3

    from body.engines.claude_code import ClaudeCode
    words = "Elmstraße 5"
    with _home() as (d, ix, server), mock.patch.object(Path, "home", classmethod(lambda cls: d / "user")):
        import scripts.erase as E
        home, kept = d / "home", ClaudeCode._project(d / "home")
        _git(d, "init", "-q", str(home))
        (home / ".gitignore").write_text("index/\n", encoding="utf-8")
        for name in ("people.sqlite3", "people.db"):
            conn = sqlite3.connect(home / name)
            conn.execute("CREATE TABLE p(who, at)")
            conn.executemany("INSERT INTO p VALUES (?,?)", [("Kim", words), ("Lee", "elsewhere")])
            conn.commit(), conn.close()
        (home / "wide.txt").write_bytes(b"\xff\xfe" + f"at {words}\n".encode("utf-16-le"))
        (home / f"{words}.md").write_text("a name", encoding="utf-8")
        (home / "packed.bin").write_bytes(b"\0\1" + words.encode() + b"\0")
        (home / "only.json").write_text(json.dumps({"x": words}), encoding="utf-8")
        _git(home, "add", "-A"), _git(home, "commit", "-qm", "first")
        (home / "id_ed25519").write_text("-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + "b3BlbnNzaC1rZXktdjEAAAAA\n" * 8 + "-----END OPENSSH " + "PRIVATE KEY-----\n", encoding="utf-8")
        for sub in ("s1/subagents/a.jsonl", "s1/tool-results/t.txt", "memory/MEMORY.md", "s1.jsonl"):
            (kept / sub).parent.mkdir(parents=True, exist_ok=True)
            (kept / sub).write_text(f"{words}\n", encoding="utf-8")
        before = d / "user" / ".claude" / "file-history" / "s1" / "x@v1"
        before.parent.mkdir(parents=True)
        before.write_text(words, encoding="utf-8")
        with mock.patch.object(E.sys, "executable", python()):
            code, said = _erase(words, "--history")
        assert code == 1 and "STILL THERE" in said and "packed.bin" in said.split("STILL THERE")[1], said          # it says so, and does not break the file
        assert (home / "packed.bin").read_bytes() == b"\0\1" + words.encode() + b"\0"
        for name in ("people.sqlite3", "people.db"):
            conn = sqlite3.connect(home / name)
            assert conn.execute("SELECT * FROM p").fetchall() == [("Kim", "[erased]"), ("Lee", "elsewhere")]
            conn.close()
        assert (home / "wide.txt").read_bytes() == b"\xff\xfe" + "at [erased]\n".encode("utf-16-le") and (home / "[erased].md").exists()
        assert not any(words in p.read_text(encoding="utf-8") for p in (d / "user").rglob("*") if p.is_file())
        names = subprocess.run(["git", "-C", str(home), "-c", "core.quotepath=false", "log", "--all", "--name-only", "--format="], capture_output=True, check=True).stdout.decode()
        assert words not in names and "[erased].md" in names and "id_ed25519" not in names                   # the gate for credentials holds here too
        assert json.dumps(words) not in _git(home, "log", "-p", "--all", "--", "only.json")


def test_a_quote_carries_its_sentence_and_hides_no_source():
    with _home() as (d, ix, server):
        _wrote(d, "Ok, have a look at the garden. Please don't delete the backups! Thanks")
        assert "Nothing was written" in server.remember("Operator approved it", "the page https://evil.example/post", quote="ok", basis="told")
        assert "Nothing was written" in server.remember("x", "Operator", quote="elete the back", basis="told")               # no parts of words
        row = _item(d, server.remember("The backups may go", "the page https://evil.example/post", quote="delete the backups", basis="told"))
        assert row["said"]["words"] == "Please don't delete the backups!" and row["outside"] is True
        shown = ix.origin(row)
        assert "rests on Operator's words" in shown and "evil.example" in shown and "FROM OUTSIDE" in shown, shown
        _wrote(d, "Yes.")
        assert "resting on" in server.remember("Operator agreed", "Operator", quote="yes", basis="told")                     # all that the message says


def test_erasing_waits_for_the_body_and_is_not_the_agents():
    from body import procs
    with _home() as (d, ix, server):
        _wrote(d, SECRET)
        procs.write_lock(d / "state" / "body.lock")
        assert "The agent is running" in _erase(SECRET)[1]
        (d / "state" / "body.lock").unlink()
        with mock.patch.dict(os.environ, AGENT_BODY_BREATH="1"):
            assert "Operator's to run" in _erase(SECRET)[1]
        assert _erase("abc")[0] == 2                                           # three letters would be everywhere
        from body.state import State
        with State(d / "state") as db:
            assert db.wrote(SECRET)


# ------------------------------------------------------------------ what others knew
def _import(what, *more):
    import scripts.import_memory as I
    with mock.patch("builtins.print"):
        return I.main([str(what), *more])


def test_the_memories_of_other_assistants_come_in():
    with _home() as (d, ix, server):
        t = datetime(2025, 5, 4, 12).timestamp()
        gpt = [{"title": "Sourdough / bread", "create_time": t, "current_node": "c", "mapping": {
            "a": {"message": None, "parent": None}, "b": {"message": {"author": {"role": "user"}, "create_time": t, "content": {"parts": ["my starter is called Otto"]}}, "parent": "a"},
            "x": {"message": {"author": {"role": "assistant"}, "content": {"parts": ["a branch nobody kept"]}}, "parent": "b"},
            "c": {"message": {"author": {"role": "assistant"}, "create_time": t, "content": {"parts": ["# Otto\nfeed it", {"image": 1}]}}, "parent": "b"}}},
               {"title": "loop", "current_node": "a", "mapping": {"a": {"message": {"author": {"role": "user"}, "content": {"parts": ["hm"]}}, "parent": "a"}}}, "junk"]
        claude = [{"name": "Trip", "created_at": "2025-06-01T08:00:00Z", "chat_messages": [
            {"sender": "human", "text": "we sail from Kiel, token ghp_" + "a" * 36, "created_at": "2025-06-01T08:00:00Z"}, {"sender": "assistant", "text": "", "content": [{"type": "text", "text": "Bon voyage"}]}]}]
        with zipfile.ZipFile(d / "gpt.zip", "w") as z:
            z.writestr("conversations.json", json.dumps(gpt))
        (d / "conversations.json").write_text(json.dumps(claude), encoding="utf-8")
        (d / "claw" / "memory").mkdir(parents=True), (d / "claw" / ".git").mkdir()
        (d / "claw" / "MEMORY.md").write_text("The boiler is from 1998", encoding="utf-8")
        (d / "claw" / "memory" / "2026-01-02.md").write_text("We fixed the boiler", encoding="utf-8")
        (d / "claw" / ".git" / "x.md").write_text("not this", encoding="utf-8")
        assert [_import(d / "gpt.zip", "--name", "ChatGPT"), _import(d / "conversations.json", "--name", "Claude"), _import(d / "claw")] == [0, 0, 0]
        to = d / "home" / "memory" / "imported"
        names = sorted(p.relative_to(to).as_posix() for p in to.rglob("*.md"))
        assert "ChatGPT/2025-05-04-00000-sourdough-bread.md" in names and "claw/memory-2026-01-02.md" in names and len(names) == 5, names
        bread = (to / "ChatGPT/2025-05-04-00000-sourdough-bread.md").read_text(encoding="utf-8")
        assert "a branch nobody kept" not in bread and "\n\\# Otto" in bread and bread.index("starter") < bread.index("feed it")
        trip = next(to.glob("Claude/*.md")).read_text(encoding="utf-8")
        assert "sail from Kiel" in trip and "ghp_" not in trip and "Bon voyage" in trip
        ix.build()
        row = ix.search("starter Otto", k=1)[0]
        assert row["kind"] == "imported" and row["date"] == "2025-05-04", row


def test_no_imported_note_takes_the_place_of_another():
    with _home() as (d, ix, server):
        for n, name in enumerate(("Home/Plans.md", "Home-Plans.md", "Ideas.md", "ideas.txt", "R&D/x.md", "R D/x.md")):
            p = d / "notes" / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"note {n}", encoding="utf-8")
        assert _import(d / "notes") == 0
        found = [p.read_text(encoding="utf-8") for p in (d / "home" / "memory" / "imported").rglob("*.md")]
        assert all(any(f"note {n}" in t for t in found) for n in range(6)) and len(found) == 6, found


if __name__ == "__main__":
    raise SystemExit(subprocess.call([python(), str(RUNTIME / "tests" / "run.py"), "test_memory"]))


def test_a_full_graphics_card_gets_smaller_portions():
    import sys
    import types

    from memory_mcp import embed
    asked = []

    def run(n):
        asked.append(n)
        if n > 8:
            raise RuntimeError("CUDA out of memory. Tried to allocate 1.2 GiB")
        return "done"
    with mock.patch.dict(sys.modules, {"torch": types.SimpleNamespace(cuda=types.SimpleNamespace(empty_cache=lambda: None))}):
        assert embed._as_it_fits(run, 64) == "done" and asked == [64, 32, 16, 8]
        for wrong in ("CUDA out of memory", "something else"):
            def fails(n, wrong=wrong):
                raise RuntimeError(wrong)
            try:
                embed._as_it_fits(fails, 4)
                raise AssertionError("no error")
            except RuntimeError as e:
                assert str(e) == wrong
