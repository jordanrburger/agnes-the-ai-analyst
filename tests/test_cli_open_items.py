import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from cli.lib import open_items
from cli.main import app
from tests._cli import CliRunner

ITEM = {
    "item_id": "it1",
    "kind": "two_answers",
    "subject": "ARR",
    "question": "Which ARR definition is right?",
    "readings": [
        {"label": "A", "statement": "ARR counts signed contracts.", "source": "Finance glossary"},
        {"label": "B", "statement": "ARR counts invoiced revenue.", "source": "Sales handbook"},
    ],
    "terms": ["ARR", "annual recurring revenue"],
    "settle_path": "/settle/item/it1",
}


@pytest.fixture(autouse=True)
def _signed_in(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_PROFILE", raising=False)
    monkeypatch.setenv("AGNES_TOKEN", "tok-a")
    monkeypatch.setenv("AGNES_SERVER", "https://agnes.example")


def _cache(tmp_path, **extra):
    path = tmp_path / "open_items.json"
    cache = {
        "disabled": False,
        **open_items.current_account(),
        "fetched_at": datetime.now(UTC).isoformat(),
        "weekly_left": 3,
        "items": [ITEM],
        "shown": {},
        **extra,
    }
    path.write_text(json.dumps(cache))
    return path


def _transcript(tmp_path, prompt):
    path = tmp_path / "t.jsonl"
    rows = [
        {"type": "user", "message": {"role": "user", "content": prompt}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}},
        {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "ARR"}]}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows))
    return path


def _payload(tmp_path, prompt="What was our ARR last quarter?", answer="Here it is.", **extra):
    return {
        "session_id": "s1",
        "cwd": str(tmp_path),
        "hook_event_name": "Stop",
        "stop_hook_active": False,
        "transcript_path": str(_transcript(tmp_path, prompt)),
        "last_assistant_message": answer,
        **extra,
    }


def test_terms_match_whole_words_only():
    assert open_items.item_matches(ITEM, ["what is arr?"])
    assert open_items.item_matches(ITEM, ["Annual Recurring Revenue grew"])
    assert not open_items.item_matches(ITEM, ["the array is sorted", "barrel"])


def test_last_user_prompt_skips_tool_results(tmp_path):
    assert open_items.last_user_prompt(str(_transcript(tmp_path, "hello ARR"))) == "hello ARR"


def test_hook_prints_one_system_message_per_session(tmp_path):
    path = _cache(tmp_path)
    spawned = []
    line = open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=spawned.append)
    out = json.loads(line)
    assert set(out) == {"systemMessage"}
    text = out["systemMessage"]
    assert text.startswith("Agnes · ARR: nobody has settled this.")
    assert "https://agnes.example/settle/item/it1" in text
    assert "agnes open-items off" in text
    assert len(text.splitlines()) <= 6
    assert spawned == [["open-items", "shown", "it1", "--session", "s1"]]
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=spawned.append) is None


def test_hook_silent_when_stop_hook_active_or_no_match(tmp_path):
    path = _cache(tmp_path)
    spawned = []
    assert (
        open_items.stop_hook_message(_payload(tmp_path, stop_hook_active=True), path=path, spawn=spawned.append) is None
    )
    assert (
        open_items.stop_hook_message(
            _payload(tmp_path, prompt="sort this array", answer="done"), path=path, spawn=spawned.append
        )
        is None
    )
    assert spawned == []


def test_hook_silent_and_refreshes_when_cache_stale(tmp_path):
    old = (datetime.now(UTC) - timedelta(days=2)).isoformat()
    path = _cache(tmp_path, fetched_at=old)
    spawned = []
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=spawned.append) is None
    assert spawned == [["open-items", "refresh"]]


def test_hook_silent_when_weekly_limit_reached(tmp_path):
    path = _cache(tmp_path, weekly_left=0)
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=lambda argv: None) is None


def test_hook_silent_after_sign_out_or_account_switch(monkeypatch, tmp_path):
    path = _cache(tmp_path)
    spawned = []
    monkeypatch.setenv("AGNES_TOKEN", "tok-b")
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=spawned.append) is None
    assert spawned == [["open-items", "refresh"]]
    monkeypatch.delenv("AGNES_TOKEN")
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=spawned.append) is None
    assert spawned == [["open-items", "refresh"]]


def test_disabled_shown_response_closes_cache(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    path = _cache(tmp_path)
    monkeypatch.setattr("cli.commands.open_items.api_post", lambda *a, **k: SimpleNamespace(status_code=404))
    r = CliRunner().invoke(app, ["open-items", "shown", "it1", "--session", "s0"])
    assert r.exit_code == 1
    assert json.loads(path.read_text())["disabled"] is True
    assert open_items.stop_hook_message(_payload(tmp_path), path=path, spawn=lambda argv: None) is None


def test_hook_command_prints_only_system_message(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    _cache(tmp_path)
    monkeypatch.setattr("cli.lib.open_items.spawn_agnes", lambda argv: None)
    r = CliRunner().invoke(app, ["hook", "open-items"], input=json.dumps(_payload(tmp_path)))
    assert r.exit_code == 0
    assert list(json.loads(r.output)) == ["systemMessage"]
    r = CliRunner().invoke(app, ["hook", "open-items"], input="not json")
    assert r.exit_code == 0 and r.output == ""
