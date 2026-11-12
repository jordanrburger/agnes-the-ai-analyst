from __future__ import annotations

import json
from pathlib import Path

_USAGE = {
    "msg_1": {
        "input_tokens": 10,
        "output_tokens": 40,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 900,
    },
    "msg_2": {
        "input_tokens": 10,
        "output_tokens": 31,
        "cache_read_input_tokens": 900,
        "cache_creation_input_tokens": 86,
    },
    "msg_3": {
        "input_tokens": 10,
        "output_tokens": 30,
        "cache_read_input_tokens": 986,
        "cache_creation_input_tokens": 77,
    },
}


def _message(session_id: str, message_id: str, uuid: str, parent: str | None, ts: str) -> dict:
    return {
        "type": "assistant",
        "uuid": uuid,
        "parentUuid": parent,
        "sessionId": session_id,
        "requestId": f"req_{message_id}",
        "timestamp": ts,
        "message": {
            "id": message_id,
            "role": "assistant",
            "model": "claude-haiku-4-5",
            "content": [{"type": "text", "text": "ok"}],
            "usage": dict(_USAGE[message_id]),
        },
    }


def _prompt(session_id: str, uuid: str, parent: str | None, ts: str) -> dict:
    return {
        "type": "user",
        "uuid": uuid,
        "parentUuid": parent,
        "sessionId": session_id,
        "timestamp": ts,
        "message": {"role": "user", "content": "next"},
    }


def _history(session_id: str) -> list[dict]:
    return [
        _prompt(session_id, "u-1", None, "2026-10-02T17:41:50.000Z"),
        _message(session_id, "msg_1", "a-1", "u-1", "2026-10-02T17:41:53.000Z"),
        _prompt(session_id, "u-2", "a-1", "2026-10-02T17:44:40.000Z"),
        _message(session_id, "msg_2", "a-2", "u-2", "2026-10-02T17:44:46.000Z"),
    ]


def _forked(session_id: str) -> list[dict]:
    return [
        *_history(session_id),
        _prompt(session_id, "u-3", "a-2", "2026-10-02T17:47:05.000Z"),
        _message(session_id, "msg_3", "a-3", "u-3", "2026-10-02T17:47:10.000Z"),
    ]


def _upload_and_process(root: Path, name: str, lines: list[dict]) -> None:
    from services.session_processors.usage import UsageProcessor

    target = root / "u1" / f"{name}.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    UsageProcessor().process_session(target, "alice@example.com", f"u1/{name}.jsonl", None, user_id="u1")


def _transcript_of_the_fork(seeded_app_both, tmp_path, monkeypatch) -> dict:
    root = tmp_path / "sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(root))
    _upload_and_process(root, "original", _history("original-session"))
    _upload_and_process(root, "fork", _forked("forked-session"))

    resp = seeded_app_both["client"].get(
        "/api/admin/sessions/u1/fork.jsonl/transcript",
        headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
    )

    assert resp.status_code == 200, resp.text
    return resp.json()


def _cost_of(message_id: str) -> float:
    from src.llm_pricing import aggregate_cost_usd

    usage = _USAGE[message_id]
    return round(
        aggregate_cost_usd(
            model="claude-haiku-4-5",
            input_tokens=usage["input_tokens"],
            output_tokens=usage["output_tokens"],
            cache_read_tokens=usage["cache_read_input_tokens"],
            cache_creation_tokens=usage["cache_creation_input_tokens"],
        ),
        6,
    )


def test_the_transcript_of_a_forked_session_prices_only_the_turns_it_made_itself(
    seeded_app_both, tmp_path, monkeypatch
):
    body = _transcript_of_the_fork(seeded_app_both, tmp_path, monkeypatch)

    costs = {entry["turn_key"]: entry["cost_usd"] for entry in body["turn_costs"]}
    if seeded_app_both["backend"] == "pg":
        assert costs == {"u-1": None, "u-2": None, "u-3": _cost_of("msg_3")}
    else:
        assert costs == {"u-1": _cost_of("msg_1"), "u-2": _cost_of("msg_2"), "u-3": _cost_of("msg_3")}


def test_the_transcript_header_of_a_forked_session_agrees_with_its_summary(seeded_app_both, tmp_path, monkeypatch):
    body = _transcript_of_the_fork(seeded_app_both, tmp_path, monkeypatch)

    assert {
        "input": body["summary"]["input_tokens"],
        "output": body["summary"]["output_tokens"],
        "cache_read": body["summary"]["cache_read_tokens"],
        "cache_creation": body["summary"]["cache_creation_tokens"],
    } == {key: body["tokens"][key] for key in ("input", "output", "cache_read", "cache_creation")}
    own_calls_only = {"input": 10, "output": 30, "cache_read": 986, "cache_creation": 77, "total": 1103}
    whole_file = {"input": 30, "output": 101, "cache_read": 1886, "cache_creation": 1063, "total": 3080}
    assert body["tokens"] == (own_calls_only if seeded_app_both["backend"] == "pg" else whole_file)
