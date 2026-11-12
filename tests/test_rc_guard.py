from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "agnes-rc-regression" / "scripts" / "rc_guard.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rc_guard", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


guard = _load()

BEFORE = {
    "lead_user_id": "u-lead",
    "lead_is_admin": True,
    "admin_members": ["lead@example.com", "sre@example.com"],
    "flags": {"news": [False, "default"], "chat": [True, "config"]},
}


def test_verify_reports_a_lead_account_that_lost_admin_and_left_the_admin_group():
    after = {"lead_user_id": "u-lead", "lead_is_admin": False}

    diffs = guard.drift(BEFORE, after)

    assert "lead account is no longer admin" in diffs
    assert "admin member removed: lead@example.com" in diffs


def test_verify_reports_added_admins_and_flags_left_toggled():
    after = {
        **BEFORE,
        "admin_members": [*BEFORE["admin_members"], "rcqa-run1-x4-u1@example.com"],
        "flags": {"news": [True, "overlay"], "chat": [True, "config"]},
    }

    assert guard.drift(BEFORE, after) == [
        "admin member added: rcqa-run1-x4-u1@example.com",
        "flag news: [False, 'default'] -> [True, 'overlay']",
    ]


def test_verify_is_clean_when_nothing_changed():
    assert guard.drift(BEFORE, dict(BEFORE)) == []


def test_leakcheck_finds_either_token_in_nested_evidence_and_in_header_files(tmp_path):
    rc_token, baseline_token = "agnes_pat_" + "x" * 32, "agnes_pat_" + "y" * 32
    output = tmp_path / "agent.output"
    output.write_text(f'curl -H "Authorization: Bearer {rc_token}" https://rc.example.com/api/me\n')
    nested = tmp_path / "C1" / "evidence" / "response.txt"
    nested.parent.mkdir(parents=True)
    nested.write_text(f"token={baseline_token}\n")
    store = tmp_path / "C1" / "analyst.auth"
    store.write_text(f"Authorization: Bearer {rc_token}\n")
    store.chmod(0o600)
    disguised = tmp_path / "C1" / "evidence" / "notes.env"
    disguised.write_text(f"copied from the transcript: {rc_token}\n")
    (tmp_path / "C1" / "findings.jsonl").write_text('{"id": "X1-1", "steps": "GET /api/me with the admin PAT"}\n')

    counts = guard.leak_counts([output, tmp_path / "C1"], [rc_token, baseline_token])

    assert counts == {str(output): 1, str(nested): 1, str(disguised): 1, str(store): 1}


def test_leakcheck_follows_symlinks_and_fails_on_an_unreadable_directory(tmp_path):
    token = "agnes_pat_" + "z" * 32
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "copied.txt").write_text(f"token={token}\n")
    agent = tmp_path / "C6"
    agent.mkdir()
    (agent / "transcript.txt").write_text("clean\n")
    (agent / "pulled").symlink_to(outside)
    (agent / "pulled_copy").symlink_to(outside)

    assert guard.leak_counts([agent], [token]) == {str((outside / "copied.txt").resolve()): 1}

    hidden = agent / "evidence"
    hidden.mkdir()
    hidden.chmod(0o000)
    try:
        with pytest.raises(PermissionError):
            guard.leak_counts([agent], [token])
    finally:
        hidden.chmod(0o700)


def test_leakcheck_refuses_a_missing_path_or_a_token_too_short_to_search_for(tmp_path):
    with pytest.raises(FileNotFoundError):
        guard.leak_counts([tmp_path / "missing"], ["agnes_pat_" + "x" * 32])

    with pytest.raises(ValueError):
        guard.leak_counts([], ["short"])


def test_only_chats_started_inside_the_run_window_are_selected():
    sessions = [
        {"id": "c1", "started_at": "2026-10-13T18:50:15+00:00"},
        {"id": "c2", "started_at": "2026-09-30T11:30:33+00:00"},
        {"id": "c3", "started_at": None},
        {"id": "c4", "started_at": "2026-10-13T19:30:00.500000+00:00"},
    ]

    picked = guard.chats_in_window(sessions, "2026-10-13T18:40", "2026-10-13T19:30")

    assert [s["id"] for s in picked] == ["c1"]
    with pytest.raises(ValueError):
        guard.chats_in_window(sessions, "2026-10-13T19:30", "2026-10-13T18:40")


def test_verify_during_the_run_tolerates_only_the_runs_local_admin():
    after = {
        **BEFORE,
        "admin_members": [
            *BEFORE["admin_members"],
            "rcqa-run1-uiadmin@example.com",
            "rcqa-run1-analyst_a@example.com",
            "intruder@example.com",
        ],
    }

    assert guard.drift(BEFORE, after, frozenset({"rcqa-run1-uiadmin@example.com"})) == [
        "admin member added: intruder@example.com",
        "admin member added: rcqa-run1-analyst_a@example.com",
    ]
    assert "admin member added: rcqa-run1-uiadmin@example.com" in guard.drift(BEFORE, after)


def test_leakcheck_counts_a_token_split_across_scan_chunks_once(tmp_path, monkeypatch):
    token = "agnes_pat_" + "q" * 32
    monkeypatch.setattr(guard, "SCAN_CHUNK_BYTES", 16)
    blob = tmp_path / "pulled.parquet"
    blob.write_bytes(b"x" * 13 + token.encode() + b"y" * 40 + token.encode())

    assert guard.leak_counts([blob], [token]) == {str(blob): 2}


class _Collector:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def pytest_collection_modifyitems(self, session, config, items) -> None:
        self.rows = [
            {"id": item.nodeid, "markers": sorted({mark.name for mark in item.iter_markers()})} for item in items
        ]


def test_remote_fast_is_not_empty_and_spends_no_tokens_browsers_or_volume(monkeypatch):
    for name in [k for k in os.environ if k.startswith("AGNES_RC_")]:
        monkeypatch.delenv(name)
    root = Path(__file__).resolve().parents[1]
    collector = _Collector()
    pytest.main(
        [str(root / "tests" / "remote"), "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist"],
        plugins=[collector],
    )
    fast = [row for row in collector.rows if "remote_fast" in row["markers"]]

    assert fast
    for forbidden in ("llm", "heavy", "ui", "codex", "sadpath", "disposable"):
        assert [row["id"] for row in fast if forbidden in row["markers"]] == []
