from __future__ import annotations

import asyncio
from unittest.mock import MagicMock

import pytest

import app.instance_config as ic


def _memory_v2(monkeypatch, on: bool) -> None:
    monkeypatch.setattr(ic, "get_memory_config", lambda: {"enabled": True} if on else None)


def _unreachable(*_args, **_kwargs):
    raise AssertionError("the legacy pipeline ran while corporate_memory_v2 is on")


@pytest.mark.parametrize("on", [True, False])
def test_legacy_runs_only_while_v2_is_off(monkeypatch, on):
    _memory_v2(monkeypatch, on)
    assert ic.legacy_corporate_memory_enabled() is (not on)


def test_collector_does_not_run_under_v2(monkeypatch):
    from services.corporate_memory import collector

    _memory_v2(monkeypatch, True)
    monkeypatch.setattr(collector, "_check_for_changes", _unreachable)
    stats = collector.collect_all(dry_run=False)
    assert stats["skipped"] is True
    assert stats["items_db_inserted"] == 0


def test_collector_still_runs_without_v2(monkeypatch):
    from services.corporate_memory import collector

    _memory_v2(monkeypatch, False)
    monkeypatch.setattr(collector, "_check_for_changes", lambda: (False, []))
    assert collector.collect_all(dry_run=False)["skipped"] is True


def test_verification_detector_neither_scans_nor_marks_sessions_under_v2(tmp_path, monkeypatch):
    from services.session_pipeline import runner
    from services.session_processors import verification

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _memory_v2(monkeypatch, True)
    monkeypatch.setattr(runner, "session_processor_state_repo", _unreachable)
    extractor = MagicMock()
    processor = verification.VerificationProcessor(extractor)
    stats = runner.run_processor(None, processor, session_data_dir=tmp_path / "sessions")
    assert stats["disabled"] is True
    assert stats["processed"] == 0
    extractor.extract_json.assert_not_called()


def test_verification_detector_is_enabled_without_v2(monkeypatch):
    from services.session_processors import verification

    _memory_v2(monkeypatch, False)
    assert verification.VerificationProcessor(MagicMock()).is_enabled() is True


def test_verification_dry_run_reports_disabled_under_v2(tmp_path, monkeypatch):
    from services.session_processors import verification

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _memory_v2(monkeypatch, True)
    extractor = MagicMock()
    result = verification.dry_run_verification_detection(extractor, limit=5, session_data_dir=tmp_path / "sessions")
    assert result["disabled"] is True
    extractor.extract_json.assert_not_called()


def test_next_action_mining_does_not_write_legacy_items_under_v2(monkeypatch):
    from app.worker import kinds_next_action_mining as mod

    _memory_v2(monkeypatch, True)
    monkeypatch.setattr(mod, "use_pg", lambda: True)
    monkeypatch.setattr(mod, "usage_repo", _unreachable)
    monkeypatch.setattr(mod, "knowledge_repo", _unreachable)
    assert mod.run_next_action_mining({}) == {"skipped": "corporate_memory_v2"}


def test_memory_mining_creates_nothing_under_v2(monkeypatch):
    from app.api import memory_mining

    _memory_v2(monkeypatch, True)
    monkeypatch.setattr(memory_mining, "memory_mining_consent_repo", _unreachable)
    monkeypatch.setattr(memory_mining, "authoring_suggestions_repo", _unreachable)
    result = asyncio.run(memory_mining.run_mining(_admin={}))
    assert result == {"created": [], "skipped_pii": 0, "skipped_existing": 0, "authors": 0}


@pytest.mark.parametrize("on", [True, False])
def test_server_config_shows_the_legacy_section_only_while_v2_is_off(seeded_app, monkeypatch, on):
    _memory_v2(monkeypatch, on)
    r = seeded_app["client"].get(
        "/api/admin/server-config", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert r.status_code == 200
    body = r.json()
    assert ("corporate_memory" in body["editable_sections"]) is (not on)
    assert ("corporate_memory" in body["sections"]) is (not on)
    assert "corporate_memory_v2" in body["editable_sections"]
