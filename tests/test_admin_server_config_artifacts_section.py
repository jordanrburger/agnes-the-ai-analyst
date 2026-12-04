"""``artifacts.code_review.model`` and ``artifacts.status_bars.*`` in
/admin/server-config.

Behaviour contract:
  - ``artifacts`` is an editable section for two leaf groups:
    ``code_review.model`` — the model the security check for per-reader live
    data uses — and ``status_bars.expiry_warning_days`` / ``status_bars.draft``
    — the reader-host status bars (design 2026-09-25 §2).
  - A save is read on the very next review job / reader-host request, no
    restart, and the section is classified ``live``.
  - Every other ``artifacts`` key is refused with a 422 and nothing is
    written: above all ``enabled`` (the ``artifacts`` switch, deliberately
    locked — turning the feature on needs a reader host, a bucket and a
    restart), and the deployment-owned ``host``.
  - An empty model clears it; the check then falls back to the ``ai:`` model.
  - ``status_bars.expiry_warning_days`` must be a non-negative integer;
    ``status_bars.draft`` must be ``"badge"`` or ``"full"``.

``seeded_app`` sets DATA_DIR to a fresh tmp dir.
"""

from __future__ import annotations

import pytest
import yaml


@pytest.fixture(autouse=True)
def _model_probe_passes(monkeypatch):
    """A new model is probed before it is saved (a real model call); these
    tests are about which keys are writable, so every probe passes here —
    tests/test_artifacts_code_review_model_picker.py covers the probe."""
    monkeypatch.setattr(
        "src.artifacts.code_review.probe_model",
        lambda model: {"ok": True, "provider": "anthropic", "model": model, "latency_ms": 1, "detail": "ok"},
    )


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, artifacts: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": artifacts}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _overlay(seeded_app) -> dict:
    import os
    from pathlib import Path

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}


def test_artifacts_is_editable_for_the_review_model_and_status_bars(seeded_app):
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "artifacts" in body["editable_sections"]
    fields = body["known_fields"]["artifacts"]
    assert set(fields) == {
        "code_review",
        "status_bars",
        "expiry_reminders",
        "access_end_reminder_hours",
        "usage_telemetry",
        "chat",
        "download_mode",
        "editor_assistant",
        "external_access",
        "object_store",
        "limits",
        "reports",
        "follows",
        "engagement",
        "live_cursors",
        "handover",
        "mcp_fetch_tools",
        "readable_link",
        "admin_overview",
        "prepared_numbers",
    }
    assert fields["external_access"]["kind"] == "select"
    assert fields["external_access"]["options"] == ["allow", "deny"]
    assert fields["external_access"]["default"] == "allow"
    assert fields["external_access"]["env_locked"] is False
    assert set(fields["object_store"]["fields"]) == {"endpoint_url", "region"}
    live_data_caps = {
        "max_rows_per_query",
        "max_parameters_per_query",
        "max_result_bytes",
        "max_refreshes_per_day",
        "viewer_query_concurrency_per_reader",
        "viewer_query_concurrency_total",
    }
    assert live_data_caps <= set(fields["limits"]["fields"])
    assert {fields["limits"]["fields"][key]["kind"] for key in live_data_caps} == {"int"}
    assert set(fields["chat"]["fields"]) == {"enabled", "selection_images"}
    assert fields["chat"]["fields"]["enabled"]["default"] is False
    assert fields["chat"]["fields"]["selection_images"]["kind"] == "int"
    assert fields["chat"]["fields"]["selection_images"]["default"] == 3
    assert set(fields["code_review"]["fields"]) == {"model"}
    assert set(fields["status_bars"]["fields"]) == {"expiry_warning_days", "draft"}
    assert set(fields["expiry_reminders"]["fields"]) == {"default_days", "enforce"}
    assert set(fields["usage_telemetry"]["fields"]) == {
        "enabled",
        "endpoint",
        "scope",
        "include_identity",
        "events",
    }
    assert "enabled" not in fields


def test_a_saved_status_bars_setting_is_used_by_the_next_request_without_a_restart(seeded_app):
    from app.instance_config import artifacts_config

    r = _post(seeded_app, {"status_bars": {"expiry_warning_days": 7, "draft": "full"}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    cfg = artifacts_config()
    assert cfg["status_bars_expiry_warning_days"] == 7
    assert cfg["status_bars_draft_mode"] == "full"
    assert _overlay(seeded_app)["artifacts"]["status_bars"] == {"expiry_warning_days": 7, "draft": "full"}


def test_a_saved_usage_telemetry_setting_is_used_by_the_next_send_without_a_restart(seeded_app):
    from app.instance_config import artifacts_config

    r = _post(
        seeded_app,
        {
            "usage_telemetry": {
                "enabled": True,
                "endpoint": "https://collector.example.com/v1/logs",
                "scope": "live",
                "include_identity": True,
                "events": False,
            }
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    cfg = artifacts_config()
    assert cfg["usage_telemetry"] == {
        "enabled": True,
        "endpoint": "https://collector.example.com/v1/logs",
        "scope": "live",
        "include_identity": True,
        "events": False,
    }
    assert _overlay(seeded_app)["artifacts"]["usage_telemetry"]["endpoint"] == "https://collector.example.com/v1/logs"


def test_saving_usage_telemetry_resumes_a_paused_flush(seeded_app, monkeypatch):
    """Spec 2026-09-26 §2 "Pipeline": a config save resumes the paused
    flush; a save that does not touch usage_telemetry does not."""
    calls: list[int] = []
    monkeypatch.setattr("src.artifacts.usage_telemetry.resume", lambda: calls.append(1))
    assert _post(seeded_app, {"status_bars": {"draft": "badge"}}).status_code == 200
    assert calls == []
    assert _post(seeded_app, {"usage_telemetry": {"scope": "live"}}).status_code == 200
    assert calls == [1]


@pytest.mark.parametrize(
    "patch",
    [
        pytest.param({"usage_telemetry": {"enabled": "yes"}}, id="usage_telemetry-0"),
        pytest.param({"usage_telemetry": {"endpoint": "http://collector.example.com/v1/logs"}}, id="usage_telemetry-1"),
        pytest.param({"usage_telemetry": {"endpoint": 42}}, id="usage_telemetry-2"),
        pytest.param({"usage_telemetry": {"scope": "everything"}}, id="usage_telemetry-3"),
        pytest.param({"usage_telemetry": {"include_identity": "on"}}, id="usage_telemetry-4"),
        pytest.param({"usage_telemetry": {"events": "no"}}, id="usage_telemetry-5"),
        pytest.param({"usage_telemetry": {"unknown_key": 1}}, id="usage_telemetry-6"),
        pytest.param({"usage_telemetry": None}, id="usage_telemetry-7"),
        pytest.param({"status_bars": {"expiry_warning_days": -1}}, id="status_bars-0"),
        pytest.param({"status_bars": {"expiry_warning_days": "seven"}}, id="status_bars-1"),
        pytest.param({"status_bars": {"expiry_warning_days": 7.5}}, id="status_bars-2"),
        pytest.param({"status_bars": {"draft": "always"}}, id="status_bars-3"),
        pytest.param({"status_bars": {"unknown_key": 1}}, id="status_bars-4"),
        pytest.param({"status_bars": None}, id="status_bars-5"),
        pytest.param({"expiry_reminders": {"default_days": 0}}, id="expiry_reminders-0"),
        pytest.param({"expiry_reminders": {"default_days": 366}}, id="expiry_reminders-1"),
        pytest.param({"expiry_reminders": {"default_days": "seven"}}, id="expiry_reminders-2"),
        pytest.param({"expiry_reminders": {"default_days": 7.5}}, id="expiry_reminders-3"),
        pytest.param({"expiry_reminders": {"enforce": "yes"}}, id="expiry_reminders-4"),
        pytest.param({"expiry_reminders": {"unknown_key": 1}}, id="expiry_reminders-5"),
        pytest.param({"expiry_reminders": None}, id="expiry_reminders-6"),
        pytest.param({"chat": {"enabled": "yes"}}, id="chat-0"),
        pytest.param({"chat": {"enabled": 1}}, id="chat-1"),
        pytest.param({"chat": {"agent_id": "x"}}, id="chat-2"),
        pytest.param({"chat": None}, id="chat-3"),
        pytest.param({"chat": True}, id="chat-4"),
        pytest.param({"chat": {"selection_images": -1}}, id="chat-5"),
        pytest.param({"chat": {"selection_images": 0}}, id="chat-6"),
        pytest.param({"chat": {"selection_images": 4}}, id="chat-7"),
        pytest.param({"chat": {"selection_images": "3"}}, id="chat-8"),
        pytest.param({"chat": {"selection_images": True}}, id="chat-9"),
        pytest.param({"chat": {"selection_images": 1.5}}, id="chat-10"),
        pytest.param({"limits": {"viewer_query_concurrency_total": 0}}, id="concurrency-0"),
        pytest.param({"limits": {"viewer_query_concurrency_total": 65}}, id="concurrency-1"),
        pytest.param({"limits": {"viewer_query_concurrency_total": "8"}}, id="concurrency-2"),
        pytest.param({"limits": {"viewer_query_concurrency_per_reader": 17}}, id="concurrency-3"),
        pytest.param({"limits": {"max_html_bytes": 1}}, id="limits-0"),
        pytest.param({"limits": {"form_response_max_bytes": 10}}, id="limits-1"),
        pytest.param({"limits": {"form_response_max_bytes": 204801}}, id="limits-2"),
        pytest.param({"limits": {"form_response_max_bytes": "4096"}}, id="limits-3"),
        pytest.param({"limits": {"form_response_max_bytes": True}}, id="limits-4"),
        pytest.param({"limits": None}, id="limits-5"),
        pytest.param({"limits": {"max_rows_per_query": 50001}}, id="limits-6"),
        pytest.param({"limits": {"max_rows_per_query": 0}}, id="limits-7"),
        pytest.param({"limits": {"max_result_bytes": 33554433}}, id="limits-8"),
        pytest.param({"limits": {"publish_row_check_s": 90}}, id="row-check-0"),
        pytest.param({"limits": {"publish_row_check_s": 0}}, id="row-check-1"),
        pytest.param({"limits": {"max_parameters_per_query": 0}}, id="parameters-0"),
        pytest.param({"limits": {"max_parameters_per_query": 101}}, id="parameters-1"),
        pytest.param({"limits": {"max_parameters_per_query": True}}, id="parameters-2"),
        pytest.param({"limits": {"max_html_bytes": 1048575}}, id="html-0"),
        pytest.param({"limits": {"max_html_bytes": 104857601}}, id="html-1"),
        pytest.param({"limits": {"max_html_bytes": True}}, id="html-2"),
        pytest.param({"limits": {"max_html_bytes": "5"}}, id="html-3"),
        pytest.param({"limits": {"max_html_bytes": 1.5}}, id="html-4"),
        pytest.param({"limits": {"max_versions_per_day": 0}}, id="versions-0"),
        pytest.param({"limits": {"max_versions_per_day": 100001}}, id="versions-1"),
        pytest.param({"limits": {"max_versions_per_day": True}}, id="versions-2"),
        pytest.param({"limits": {"max_versions_per_day": "5"}}, id="versions-3"),
        pytest.param({"limits": {"max_live_versions": 0}}, id="versions-4"),
        pytest.param({"limits": {"max_live_versions": 100001}}, id="versions-5"),
        pytest.param({"limits": {"max_live_versions": True}}, id="versions-6"),
        pytest.param({"limits": {"max_live_versions": "5"}}, id="versions-7"),
        pytest.param({"limits": {"max_fetches_per_artifact": 51}}, id="fetch-0"),
        pytest.param({"limits": {"max_fetch_pages": 0}}, id="fetch-1"),
        pytest.param({"limits": {"max_fetch_calls_per_day": True}}, id="fetch-2"),
        pytest.param({"mcp_fetch_tools": "github/search_issues"}, id="fetch-tools-0"),
        pytest.param({"mcp_fetch_tools": ["search_issues"]}, id="fetch-tools-1"),
        pytest.param({"mcp_fetch_tools": [1]}, id="fetch-tools-2"),
        pytest.param({"mcp_fetch_tools": None}, id="fetch-tools-3"),
    ],
)
def test_an_invalid_artifacts_value_is_refused_and_nothing_is_written(seeded_app, patch):
    r = _post(seeded_app, patch)
    assert r.status_code == 422, r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_a_saved_mcp_fetch_tool_list_and_fetch_limit_are_read_by_the_next_call(seeded_app):
    from app.instance_config import artifacts_limits, artifacts_mcp_fetch_tools

    assert artifacts_mcp_fetch_tools() == frozenset()
    assert artifacts_limits()["max_fetch_calls_per_day"] == 20000
    r = _post(seeded_app, {"mcp_fetch_tools": ["github/search_issues"], "limits": {"max_fetch_pages": 20}})
    assert r.status_code == 200, r.text
    assert artifacts_mcp_fetch_tools() == frozenset({"github/search_issues"})
    assert artifacts_limits()["max_fetch_pages"] == 20


def test_usage_telemetry_endpoint_may_be_cleared_with_an_empty_string(seeded_app):
    _post(seeded_app, {"usage_telemetry": {"endpoint": "https://collector.example.com/v1/logs"}})
    r = _post(seeded_app, {"usage_telemetry": {"endpoint": ""}})
    assert r.status_code == 200, r.text
    from app.instance_config import artifacts_config

    assert artifacts_config()["usage_telemetry"]["endpoint"] == ""


def test_a_saved_expiry_reminders_setting_is_used_by_the_next_call_without_a_restart(seeded_app):
    from app.instance_config import artifacts_config

    r = _post(seeded_app, {"expiry_reminders": {"default_days": 30, "enforce": True}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    cfg = artifacts_config()
    assert cfg["expiry_reminders_default_days"] == 30
    assert cfg["expiry_reminders_enforce"] is True
    assert _overlay(seeded_app)["artifacts"]["expiry_reminders"] == {"default_days": 30, "enforce": True}


def test_a_saved_chat_switch_is_used_by_the_next_call_without_a_restart(seeded_app):
    """``artifacts.chat.enabled`` (Ask Agnes, spec §5.2): off by default,
    read per call by ``artifact_chat_enabled()`` — never a ``Switch`` row,
    the ``artifacts`` section is locked."""
    from app.instance_config import artifact_chat_enabled

    assert artifact_chat_enabled() is False
    r = _post(seeded_app, {"chat": {"enabled": True}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    assert artifact_chat_enabled() is True
    assert _overlay(seeded_app)["artifacts"]["chat"] == {"enabled": True}
    assert _post(seeded_app, {"chat": {"enabled": False}}).status_code == 200
    assert artifact_chat_enabled() is False


def test_a_saved_selection_image_limit_is_used_by_the_next_call_without_a_restart(seeded_app):
    from app.instance_config import artifact_chat_selection_images

    assert artifact_chat_selection_images() == 3
    r = _post(seeded_app, {"chat": {"selection_images": 1}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    assert artifact_chat_selection_images() == 1
    assert _post(seeded_app, {"chat": {"selection_images": 2}}).status_code == 200
    assert artifact_chat_selection_images() == 2
    assert _overlay(seeded_app)["artifacts"]["chat"] == {"selection_images": 2}


def test_a_saved_model_is_used_by_the_next_check_without_a_restart(seeded_app):
    from src.artifacts.code_review import review_config

    r = _post(seeded_app, {"code_review": {"model": "claude-opus-5-5"}})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["artifacts"] == "live"
    assert review_config()["model"] == "claude-opus-5-5"
    assert _overlay(seeded_app)["artifacts"]["code_review"]["model"] == "claude-opus-5-5"


def test_an_empty_model_falls_back_to_the_ai_model(seeded_app):
    from src.artifacts.code_review import review_config

    assert _post(seeded_app, {"code_review": {"model": "claude-opus-5-5"}}).status_code == 200
    assert _post(seeded_app, {"code_review": {"model": ""}}).status_code == 200
    assert review_config()["model"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"host": "hub.example.com"},
        {"code_review": {"enabled": False}},
        {"code_review": {"timeout_seconds": 5}},
    ],
)
def test_every_other_artifacts_key_is_refused_and_nothing_is_written(seeded_app, patch):
    r = _post(seeded_app, patch)
    assert r.status_code == 422, r.text
    assert "artifacts.code_review.model" in r.text
    assert "artifacts" not in _overlay(seeded_app)


@pytest.mark.parametrize(
    "object_store",
    [{"bucket": "other-bucket"}, {"prefix": "other/prefix"}],
)
def test_object_store_keys_other_than_endpoint_and_region_are_refused(seeded_app, object_store):
    r = _post(seeded_app, {"object_store": object_store})
    assert r.status_code == 422, r.text
    assert "only endpoint_url and region" in r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_object_store_endpoint_and_region_save(seeded_app):
    r = _post(seeded_app, {"object_store": {"endpoint_url": "https://s3.example.com", "region": "eu-1"}})
    assert r.status_code == 200, r.text
    assert _overlay(seeded_app)["artifacts"]["object_store"] == {
        "endpoint_url": "https://s3.example.com",
        "region": "eu-1",
    }


@pytest.mark.parametrize(
    "endpoint_url",
    [
        "http://169.254.169.254",
        "http://169.254.169.254/latest/meta-data/",
        "https://169.254.10.1:8443",
        "http://[fe80::1]:8333",
        "http://[fd00:ec2::254]",
        "http://[::ffff:169.254.169.254]",
        "http://2852039166",
        "http://169.254.43518",
        "http://metadata.google.internal",
        "http://METADATA.GOOGLE.INTERNAL.",
        "http://metadata",
        "http://user:pass@s3.example.com",
    ],
)
def test_object_store_endpoint_refuses_metadata_and_link_local_targets(seeded_app, endpoint_url):
    r = _post(seeded_app, {"object_store": {"endpoint_url": endpoint_url}})
    assert r.status_code == 422, r.text
    assert "artifacts" not in _overlay(seeded_app)


@pytest.mark.parametrize(
    "endpoint_url",
    [
        "http://seaweedfs:8333",
        "http://minio.internal:9000",
        "http://10.0.0.5:9000",
        "http://[fd00::5]:8333",
        "https://storage.googleapis.com",
        "",
    ],
)
def test_object_store_endpoint_allows_internal_hosts(seeded_app, endpoint_url):
    r = _post(seeded_app, {"object_store": {"endpoint_url": endpoint_url}})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("bad", [42, ["claude-opus-5-5"], {"id": "x"}])
def test_a_model_that_is_not_a_string_is_refused(seeded_app, bad):
    r = _post(seeded_app, {"code_review": {"model": bad}})
    assert r.status_code == 422, r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_a_non_admin_cannot_save_it(seeded_app):
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": {"code_review": {"model": "claude-opus-5-5"}}}},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert r.status_code == 403, r.text


# -- a realistically populated section -----------------------------------------------

_POPULATED = {
    "enabled": True,
    "host": "hub.agnes.example.com",
    "external_access": "allow",
    "object_store": {"bucket": "agnes-artifacts", "prefix": "agnes/artifacts", "region": "auto"},
    "summaries": {"llm_enabled": True},
    "code_review": {"model": "claude-sonnet-5", "timeout_seconds": 90},
    "status_bars": {"expiry_warning_days": 7, "draft": "full"},
    "expiry_reminders": {"default_days": 21, "enforce": True},
    "usage_telemetry": {
        "enabled": True,
        "endpoint": "https://collector.example.com/v1/logs",
        "scope": "live",
        "include_identity": True,
        "events": False,
    },
    "chat": {"enabled": True},
}


def _seed_overlay(seeded_app, artifacts: dict) -> None:
    import os
    from pathlib import Path

    import app.instance_config as ic

    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text(yaml.dump({"artifacts": artifacts}))
    ic._instance_config = None


def test_the_form_gets_only_the_editable_leaf_of_a_populated_section(seeded_app):
    _seed_overlay(seeded_app, _POPULATED)
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    # The form posts back every key it renders, so it must render nothing the
    # save would refuse.
    assert r.json()["sections"]["artifacts"] == {
        "code_review": {"model": "claude-sonnet-5"},
        "status_bars": {"expiry_warning_days": 7, "draft": "full"},
        "expiry_reminders": {"default_days": 21, "enforce": True},
        "usage_telemetry": _POPULATED["usage_telemetry"],
        "chat": {"enabled": True},
        "external_access": "allow",
        "object_store": {"region": "auto"},
    }


def test_saving_what_the_form_shows_succeeds_and_keeps_every_other_key(seeded_app):
    _seed_overlay(seeded_app, _POPULATED)
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    shown = c.get("/api/admin/server-config", headers=_auth(token)).json()["sections"]["artifacts"]
    shown["code_review"]["model"] = "claude-opus-5-5"
    r = _post(seeded_app, shown)
    assert r.status_code == 200, r.text
    on_disk = _overlay(seeded_app)["artifacts"]
    assert on_disk["code_review"] == {"model": "claude-opus-5-5", "timeout_seconds": 90}
    assert on_disk["status_bars"] == {"expiry_warning_days": 7, "draft": "full"}
    assert on_disk["expiry_reminders"] == {"default_days": 21, "enforce": True}
    assert on_disk["usage_telemetry"] == _POPULATED["usage_telemetry"]
    assert on_disk["chat"] == {"enabled": True}
    for key in ("enabled", "host", "external_access", "object_store", "summaries"):
        assert on_disk[key] == _POPULATED[key], key


def test_an_export_of_a_populated_section_applies_back_cleanly(seeded_app):
    _seed_overlay(seeded_app, _POPULATED)
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    exported = c.get("/api/admin/server-config/overlay", headers=_auth(token)).json()["sections"]
    assert exported["artifacts"] == {
        "code_review": {"model": "claude-sonnet-5"},
        "status_bars": {"expiry_warning_days": 7, "draft": "full"},
        "expiry_reminders": {"default_days": 21, "enforce": True},
        "usage_telemetry": _POPULATED["usage_telemetry"],
        "chat": {"enabled": True},
        "external_access": "allow",
        "object_store": {"region": "auto"},
    }
    r = c.post("/api/admin/server-config", json={"sections": exported}, headers=_auth(token))
    assert r.status_code == 200, r.text
    assert _overlay(seeded_app)["artifacts"] == _POPULATED


def test_an_export_omits_the_section_when_no_editable_leaf_is_set(seeded_app):
    _seed_overlay(seeded_app, {"summaries": {"llm_enabled": True}})
    exported = (
        seeded_app["client"]
        .get("/api/admin/server-config/overlay", headers=_auth(seeded_app["admin_token"]))
        .json()["sections"]
    )
    assert "artifacts" not in exported


def test_a_null_code_review_is_refused_so_it_cannot_wipe_the_subtree(seeded_app):
    _seed_overlay(seeded_app, {"code_review": {"model": "claude-sonnet-5", "timeout_seconds": 90}})
    r = _post(seeded_app, {"code_review": None})
    assert r.status_code == 422, r.text
    assert _overlay(seeded_app)["artifacts"]["code_review"] == {"model": "claude-sonnet-5", "timeout_seconds": 90}


def test_a_whitespace_only_model_is_refused(seeded_app):
    r = _post(seeded_app, {"code_review": {"model": "   "}})
    assert r.status_code == 422, r.text
    assert "empty value" in r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_a_saved_stream_download_mode_survives_a_save_of_another_field(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = _post(seeded_app, {"download_mode": "stream", "object_store": {"endpoint_url": "http://seaweedfs:8333"}})
    assert r.status_code == 200, r.text
    shown = c.get("/api/admin/server-config", headers=_auth(token)).json()["sections"]["artifacts"]
    assert shown["download_mode"] == "stream"
    assert shown["object_store"]["endpoint_url"] == "http://seaweedfs:8333"
    shown.setdefault("status_bars", {})["draft"] = "full"
    r = _post(seeded_app, shown)
    assert r.status_code == 200, r.text
    on_disk = _overlay(seeded_app)["artifacts"]
    assert on_disk["download_mode"] == "stream"
    assert on_disk["object_store"]["endpoint_url"] == "http://seaweedfs:8333"
    assert on_disk["status_bars"]["draft"] == "full"
    exported = c.get("/api/admin/server-config/overlay", headers=_auth(token)).json()["sections"]
    assert exported["artifacts"]["download_mode"] == "stream"


def test_every_editable_artifacts_key_reaches_the_form():
    from app.api.admin import _ARTIFACTS_EDITABLE_TOP_KEYS, _PARTIAL_SECTION_LEAVES

    assert _ARTIFACTS_EDITABLE_TOP_KEYS <= {path[0] for path in _PARTIAL_SECTION_LEAVES["artifacts"]}


def test_saved_viewer_query_concurrency_is_read_by_the_next_refresh(seeded_app, monkeypatch):
    from src.artifacts.live_data import _viewer_query_concurrency

    assert _viewer_query_concurrency() == (4, 8)
    r = _post(seeded_app, {"limits": {"viewer_query_concurrency_per_reader": 2, "viewer_query_concurrency_total": 64}})
    assert r.status_code == 200, r.text
    assert _viewer_query_concurrency() == (2, 64)
    r = _post(seeded_app, {"limits": {"viewer_query_concurrency_total": None}})
    assert r.status_code == 200, r.text
    assert _viewer_query_concurrency() == (2, 8)
    from app import instance_config

    monkeypatch.setattr(
        instance_config,
        "_instance_config",
        {"artifacts": {"limits": {"viewer_query_concurrency_total": None, "max_rows_per_query": None}}},
    )
    assert _viewer_query_concurrency() == (4, 8)
    assert instance_config.artifacts_limits()["max_rows_per_query"] == 5000


@pytest.mark.parametrize("value", ["20s", 90, 0, True, [5]])
def test_a_malformed_publish_row_check_deadline_falls_back_to_the_default(monkeypatch, value):
    from app import instance_config

    monkeypatch.setattr(instance_config, "_instance_config", {"artifacts": {"limits": {"publish_row_check_s": value}}})
    limits = instance_config.artifacts_limits()
    assert limits["publish_row_check_s"] == 20
    assert limits["max_rows_per_query"] == 5000


def test_a_saved_form_response_cap_is_used_by_the_next_call_without_a_restart(seeded_app):
    from app.instance_config import artifacts_limits

    assert artifacts_limits()["form_response_max_bytes"] == 32768
    r = _post(seeded_app, {"limits": {"form_response_max_bytes": 4096}})
    assert r.status_code == 200, r.text
    assert artifacts_limits()["form_response_max_bytes"] == 4096
    assert _overlay(seeded_app)["artifacts"]["limits"] == {"form_response_max_bytes": 4096}
    r = _post(seeded_app, {"limits": {"max_rows_per_query": 50000, "max_result_bytes": 33554432}})
    assert r.status_code == 200, r.text
    assert artifacts_limits()["max_rows_per_query"] == 50000
    assert artifacts_limits()["max_result_bytes"] == 33554432


@pytest.fixture
def _no_external_access_pin(monkeypatch):
    monkeypatch.delenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", raising=False)


def test_turning_public_links_off_persists_and_is_live(seeded_app, _no_external_access_pin):
    from app.instance_config import artifacts_config

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    assert artifacts_config()["external_access"] == "allow"
    r = _post(seeded_app, {"external_access": "deny"})
    assert r.status_code == 200, r.text
    assert artifacts_config()["external_access"] == "deny"
    assert _overlay(seeded_app)["artifacts"]["external_access"] == "deny"
    shown = c.get("/api/admin/server-config", headers=_auth(token)).json()["sections"]["artifacts"]
    assert shown["external_access"] == "deny"
    exported = c.get("/api/admin/server-config/overlay", headers=_auth(token)).json()["sections"]
    assert exported["artifacts"]["external_access"] == "deny"


def test_saving_another_artifacts_setting_keeps_deny(seeded_app, _no_external_access_pin):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    assert _post(seeded_app, {"external_access": "deny"}).status_code == 200
    shown = c.get("/api/admin/server-config", headers=_auth(token)).json()["sections"]["artifacts"]
    shown.setdefault("status_bars", {})["draft"] = "full"
    r = _post(seeded_app, shown)
    assert r.status_code == 200, r.text
    on_disk = _overlay(seeded_app)["artifacts"]
    assert on_disk["external_access"] == "deny"
    assert on_disk["status_bars"]["draft"] == "full"


def test_switching_back_to_allow_restores_public_links(seeded_app, _no_external_access_pin):
    from app.instance_config import artifacts_config

    assert _post(seeded_app, {"external_access": "deny"}).status_code == 200
    assert _post(seeded_app, {"external_access": "allow"}).status_code == 200
    assert artifacts_config()["external_access"] == "allow"


@pytest.mark.parametrize("bad", ["Deny", "", "public", True, 1, None])
def test_an_invalid_external_access_value_is_refused_and_nothing_is_written(seeded_app, bad):
    r = _post(seeded_app, {"external_access": bad})
    assert r.status_code == 422, r.text
    assert "artifacts" not in _overlay(seeded_app)


def test_a_pinned_external_access_is_shown_locked_and_refuses_a_save(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    c = seeded_app["client"]
    r = c.get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    spec = r.json()["known_fields"]["artifacts"]["external_access"]
    assert spec["env_locked"] is True
    assert spec["env_var"] == "AGNES_ARTIFACTS_EXTERNAL_ACCESS"
    assert spec["default"] == "deny"
    refused = _post(seeded_app, {"external_access": "allow"})
    assert refused.status_code == 409, refused.text
    detail = refused.json()["detail"]
    assert detail["error"] == "field_locked_by_deployment"
    assert detail["field"] == "external_access"
    assert "artifacts" not in _overlay(seeded_app)


def test_an_invalid_env_value_does_not_pin_the_field(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "maybe")
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    spec = r.json()["known_fields"]["artifacts"]["external_access"]
    assert spec["env_locked"] is False
    assert spec["default"] == "allow"
    assert _post(seeded_app, {"external_access": "deny"}).status_code == 200


def test_a_save_without_external_access_is_not_refused_while_it_is_pinned(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    assert _post(seeded_app, {"status_bars": {"draft": "full"}}).status_code == 200


def test_a_pinned_external_access_is_shown_as_the_section_value(seeded_app, monkeypatch):
    _seed_overlay(seeded_app, {"external_access": "allow"})
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    body = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"])).json()
    assert body["sections"]["artifacts"]["external_access"] == "deny"
    assert body["known_fields"]["artifacts"]["external_access"]["env_locked"] is True


def test_a_pinned_value_is_not_written_into_the_exported_overlay(seeded_app, monkeypatch):
    _seed_overlay(seeded_app, {"external_access": "allow"})
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    exported = (
        seeded_app["client"]
        .get("/api/admin/server-config/overlay", headers=_auth(seeded_app["admin_token"]))
        .json()["sections"]
    )
    assert exported["artifacts"]["external_access"] == "allow"


def test_saved_version_limits_are_used_by_the_next_call_and_null_resets_them(seeded_app):
    from app.instance_config import artifacts_limits

    assert artifacts_limits()["max_versions_per_day"] == 200
    assert artifacts_limits()["max_live_versions"] == 9999
    r = _post(seeded_app, {"limits": {"form_response_max_bytes": 4096}})
    assert r.status_code == 200, r.text
    r = _post(seeded_app, {"limits": {"max_versions_per_day": 500, "max_live_versions": 20000}})
    assert r.status_code == 200, r.text
    limits = artifacts_limits()
    assert limits["max_versions_per_day"] == 500
    assert limits["max_live_versions"] == 20000
    assert limits["form_response_max_bytes"] == 4096
    for edge in (1, 100000):
        r = _post(seeded_app, {"limits": {"max_versions_per_day": edge, "max_live_versions": edge}})
        assert r.status_code == 200, r.text
        assert artifacts_limits()["max_versions_per_day"] == edge
        assert artifacts_limits()["max_live_versions"] == edge
    r = _post(seeded_app, {"limits": {"max_versions_per_day": None, "max_live_versions": None}})
    assert r.status_code == 200, r.text
    assert artifacts_limits()["max_versions_per_day"] == 200
    assert artifacts_limits()["max_live_versions"] == 9999


def test_saved_html_limit_accepts_its_bounds_is_used_by_the_next_call_and_null_resets_it(seeded_app):
    from app.instance_config import artifacts_limits

    assert artifacts_limits()["max_html_bytes"] == 31457280
    assert _post(seeded_app, {"limits": {"form_response_max_bytes": 4096}}).status_code == 200
    for value in (1048576, 104857600, 52428800):
        r = _post(seeded_app, {"limits": {"max_html_bytes": value}})
        assert r.status_code == 200, r.text
        assert artifacts_limits()["max_html_bytes"] == value
    assert artifacts_limits()["form_response_max_bytes"] == 4096
    r = _post(seeded_app, {"limits": {"max_html_bytes": None}})
    assert r.status_code == 200, r.text
    assert artifacts_limits()["max_html_bytes"] == 31457280
