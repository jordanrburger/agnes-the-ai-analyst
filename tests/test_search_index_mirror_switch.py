from __future__ import annotations

import pytest
import sqlalchemy as sa

from app.instance_config import reset_cache
from src.search.index_mirror import mirror_safely


@pytest.mark.parametrize("on", [True, False])
def test_the_mirror_runs_only_while_the_switch_is_on(tmp_path, monkeypatch, on):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "instance.yaml").write_text(f"features:\n  search_index_mirror: {str(on).lower()}\n")
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    reset_cache()
    calls = []
    with sa.create_engine("sqlite://").connect() as conn:
        mirror_safely(conn, "x", lambda: calls.append(1))
    assert calls == ([1] if on else [])


def test_the_mirror_is_off_without_a_setting(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    reset_cache()
    calls = []
    with sa.create_engine("sqlite://").connect() as conn:
        mirror_safely(conn, "x", lambda: calls.append(1))
    assert calls == []


def test_a_removal_runs_while_the_switch_is_off(tmp_path, monkeypatch):
    (tmp_path / "state").mkdir()
    monkeypatch.setenv("STATE_DIR", str(tmp_path / "state"))
    reset_cache()
    calls = []
    with sa.create_engine("sqlite://").connect() as conn:
        mirror_safely(conn, "x", lambda: calls.append("create"))
        mirror_safely(conn, "x", lambda: calls.append("remove"), removal=True)
    assert calls == ["remove"]
