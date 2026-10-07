from __future__ import annotations

import pytest

SID = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"
CODEX_SID = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
CLAUDE = [{"sessionId": SID, "type": "user"}]
CODEX = [{"sessionId": CODEX_SID, "type": "user", "client": "codex"}]


@pytest.mark.parametrize(
    ("file_name", "turns", "expected"),
    [
        (f"{SID}.jsonl", CLAUDE, ("claude_code", SID)),
        ("resumed.jsonl", CLAUDE, None),
        ("subagent-1.jsonl", CLAUDE, None),
        (f"chat-{SID}.jsonl", CLAUDE, None),
        (f"{SID}.jsonl.bak", CLAUDE, None),
        (f"rollout-2026-10-03T17-28-00-{CODEX_SID}.jsonl", CODEX, ("codex", CODEX_SID)),
        (f"{CODEX_SID}.jsonl", CODEX, None),
        ("rollout-2026-10-03T17-28-00-other.jsonl", CODEX, None),
        (f"rollout-2026-10-03T17-28-00-{CODEX_SID}.jsonl", CLAUDE, None),
        (f"{SID}.jsonl", [], None),
        (f"{SID}.jsonl", [{"type": "user"}], None),
    ],
)
def test_own_session_rule(file_name, turns, expected):
    from services.session_processors.telemetry_merge import own_session

    assert own_session(file_name, turns) == expected


def test_an_uploaded_file_path_is_contained_in_a_session_root(tmp_path, monkeypatch):
    from services.session_processors.telemetry_merge import uploaded_file_path

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    directory = tmp_path / "user_sessions" / "u1"
    directory.mkdir(parents=True)
    (directory / "a.jsonl").write_text("{}\n")
    assert uploaded_file_path("u1/a.jsonl") == (directory / "a.jsonl").resolve()
    assert uploaded_file_path("u1/missing.jsonl") is None
    assert uploaded_file_path("a.jsonl") is None
    assert uploaded_file_path("../u1/a.jsonl") is None
    assert uploaded_file_path("u1/../u1/a.jsonl") is None
