from __future__ import annotations

import pytest
import yaml

from src.corporate_memory import checks


@pytest.fixture
def overlay(tmp_path, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    (tmp_path / "state").mkdir()

    def write(block: dict) -> None:
        (tmp_path / "state" / "instance.yaml").write_text(yaml.safe_dump({"corporate_memory_v2": block}))
        ic.reset_cache()

    yield write
    ic.reset_cache()


class Unprintable:
    def __str__(self) -> str:
        raise ZeroDivisionError


@pytest.mark.parametrize("argument", [None, 42, [Unprintable()]])
def test_an_unreadable_argument_still_returns_a_result(overlay, argument):
    overlay({"enabled": False})
    assert checks.request_memory_checks(argument) == {
        "status": "disabled",
        "reason": "corporate_memory_v2 disabled",
        "proposal_ids": [],
    }


def test_disabled_says_why(overlay):
    overlay({"enabled": False})
    assert checks.request_memory_checks(["prop_1"])["reason"] == "corporate_memory_v2 disabled"
    overlay({"enabled": True, "check_daily_budget_usd": 0})
    assert checks.request_memory_checks(["prop_1"])["status"] == "disabled"


def test_duckdb_is_disabled_not_an_error(overlay):
    overlay({"enabled": True, "check_daily_budget_usd": 5})
    out = checks.request_memory_checks(["prop_1"])
    assert (out["status"], out["reason"]) == ("disabled", "requires the Postgres app-state backend")
