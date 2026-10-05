from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
import yaml

RETIRED = {"data_source": {"bigquery": {"project": "my-test-project", "enforcement_mode": "passthrough"}}}


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


@pytest.fixture
def leftover(seeded_app):
    from app.instance_config import reset_cache

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(RETIRED))
    reset_cache()
    yield seeded_app
    reset_cache()


def test_the_panel_does_not_show_a_leftover_mode(leftover):
    r = leftover["client"].get("/api/admin/server-config", headers=_auth(leftover))
    assert r.status_code == 200, r.text
    bigquery = r.json()["sections"]["data_source"]["bigquery"]
    assert "enforcement_mode" not in bigquery
    assert bigquery["project"] == "my-test-project"


def test_setting_the_retired_key_is_refused(leftover):
    r = leftover["client"].post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"bigquery": {"enforcement_mode": "service"}}}},
        headers=_auth(leftover),
    )
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "retired_key"
    assert detail["field"] == "data_source.bigquery.enforcement_mode"


def test_the_retired_key_can_be_cleared(leftover):
    r = leftover["client"].post(
        "/api/admin/server-config",
        json={"sections": {"data_source": {"bigquery": {"enforcement_mode": None}}}},
        headers=_auth(leftover),
    )
    assert r.status_code == 200, r.text


def test_a_leftover_mode_warns_once(leftover, caplog):
    import app.instance_config as ic

    ic._warned_once_keys.discard("retired_bigquery_enforcement_mode")
    with caplog.at_level(logging.WARNING, logger="app.instance_config"):
        assert ic.warn_retired_bigquery_enforcement_mode() is True
        assert ic.warn_retired_bigquery_enforcement_mode() is True
    warnings = [r for r in caplog.records if "data_source.bigquery.enforcement_mode" in r.getMessage()]
    assert len(warnings) == 1
    assert "source connection" in warnings[0].getMessage()


def test_no_warning_without_a_leftover(seeded_app, caplog):
    import app.instance_config as ic

    ic._warned_once_keys.discard("retired_bigquery_enforcement_mode")
    with caplog.at_level(logging.WARNING, logger="app.instance_config"):
        assert ic.warn_retired_bigquery_enforcement_mode() is False
    assert not [r for r in caplog.records if "enforcement_mode" in r.getMessage()]
