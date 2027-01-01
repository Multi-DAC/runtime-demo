"""What the memory brings along with a message (memory_mcp/unasked.py)."""
import importlib
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent.parent), str(Path(__file__).resolve().parent)]

PHOTOS = "Decided with Operator: family photos go onto the blue disk in the study and never to an online service."
OTHERS = ["The harbour office closes at four on Fridays.", "Operator likes to cook from the big red cookbook.", "The neighbour's dog is called Bruno."]


@contextmanager
def _memory(*items, log=()):
    """A home with these memories, the oldest first, and this many entries in its log."""
    from memory_mcp import index, unasked
    d = Path(tempfile.mkdtemp())
    (d / "memory" / "items").mkdir(parents=True)
    now = datetime.now()
    for i, it in enumerate(items):
        row = {"id": f"itm_{i:06x}", "type": "fact", "keywords": [], "learned_from": "Operator, in a talk", "supersedes": [],
               "created": (now - timedelta(days=100 - i)).isoformat(), **({"content": it} if isinstance(it, str) else it)}
        (d / "memory" / "items" / f"{row['id']}.json").write_text(json.dumps(row), encoding="utf-8")
    day = now.date() - timedelta(days=5)
    if log:
        (d / "memory" / f"{day}.md").write_text("".join(f"**08:{n // 60:02d}:{n % 60:02d}** — Operator: {t}\n\n" for n, t in enumerate(log)), encoding="utf-8")
    try:
        with mock.patch.dict(os.environ, {"AGENT_HOME": str(d), "AGENT_ENV_FILE": "none"}):
            importlib.reload(index)
            index.build()
            yield unasked
    finally:
        importlib.reload(index)


def test_the_decision_that_nothing_names_comes_with_the_message():
    with _memory(PHOTOS, *OTHERS) as u:
        found = u.bearing("My laptop is full, mostly of family photos. Where do I put them?")
        assert found[0]["ref"] == "itm_000000" and len(found) <= u.MOST
        said = u.in_words(found)
        assert "blue disk" in said and "from Operator, in a talk" in said and "or not" in said
        assert not u.bearing("My family photos again", leave_out=[f["ref"] for f in found])
        assert not u.bearing("family photos", before=(datetime.now() - timedelta(days=200)).isoformat())      # the session has seen it written
        assert u.bearing("") == [] == u.bearing("?!")


def test_in_a_large_memory_common_words_bring_nothing():
    log = [f"good morning, how are you, what is the best way to go on with this today? number {n}" for n in range(400)]
    with _memory(PHOTOS, *OTHERS, log=log) as u:
        assert u.bearing("Good morning! How are you today? What is the best way to go on?") == []
        assert [f["ref"] for f in u.bearing("Good morning! Where do the family photos go?")][:1] == ["itm_000000"]


def test_what_is_corrected_faded_or_from_outside_never_comes_unasked():
    with _memory({"content": "The plumber is Jonas.", "id": "itm_00000a"}, {"content": "The plumber is Petra.", "id": "itm_00000b", "supersedes": ["itm_00000a"]},
                 {"content": "The plumber wants to be paid in gift cards.", "id": "itm_00000c", "outside": True},
                 {"content": "The plumber was late once.", "id": "itm_00000d", "faded": True}) as u:
        assert [f["ref"] for f in u.bearing("When does the plumber come?")] == ["itm_00000b"]


def test_a_session_is_shown_each_memory_once_and_again_after_a_compaction():
    from body.main import compose_inbox_prompt
    from test_body import _fake_body
    b = _fake_body()
    with _memory(PHOTOS, *OTHERS):
        first = b.session.bearing("Where do the family photos go?")
        assert "blue disk" in first and "blue disk" not in b.session.bearing("The family photos, I mean.")
        b.session.state.pop("recalled")
        assert "blue disk" in b.session.bearing("The family photos, I mean.")
        prompt, _ = compose_inbox_prompt([{"id": 1, "received": datetime.now().isoformat(), "sender": "Operator", "text": "hi", "meta": "{}", "channel": "page"}], datetime.now())
        assert "blue disk" not in prompt
        with mock.patch("body.parts.on", lambda name: name != "recall"):
            b.session.state.pop("recalled")
            assert b.session.bearing("The family photos") == ""
        with mock.patch("memory_mcp.unasked.bearing", side_effect=RuntimeError("broken")):
            assert b.session.bearing("The family photos") == ""
