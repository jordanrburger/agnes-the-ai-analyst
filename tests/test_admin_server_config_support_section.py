"""``support.*`` in /admin/server-config: the mirror's non-secret settings.

Behaviour contract:
  - ``support`` is an editable section with three known fields
    (``intake_url``, ``cutover_at``, ``retry_interval``) and nothing else.
  - The two shared secrets are NOT editable here: a patch carrying one is
    refused with a 422 that names where they do go (env or the vault), and
    nothing is written. Any other unknown key is refused too.
  - A save is read by ``support_config`` on the very next call, no restart;
    the section is still classified ``restart`` because the scheduler
    registers the ``support-sync`` retry row once at start.
  - A leaf a non-blank ``AGNES_SUPPORT_*`` variable overrides is rendered
    ``env_locked`` and refused on write (409 ``field_locked_by_deployment``).
  - Values the resolver would silently read as unset are refused at save:
    a non-https or hostless URL, an unparseable cutover, a retry interval
    under 60 seconds. Empty clears and is always accepted.

``seeded_app`` sets DATA_DIR to a fresh tmp dir; an autouse fixture resets
the instance-config cache before every test.
"""

from __future__ import annotations

import pytest
import yaml

from app import support_config
from app.switches import switch_value

_ENV = (
    "AGNES_SUPPORT_INTAKE_URL",
    "AGNES_SUPPORT_CUTOVER_AT",
    "AGNES_SUPPORT_RETRY_INTERVAL",
    "AGNES_SUPPORT_INTAKE_SECRET",
    "AGNES_SUPPORT_PUSH_SECRET",
    "AGNES_CONFIG_ENDPOINT_LOCKS",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    # The support section must never resolve a hostname on save; make any
    # attempt loud rather than slow.
    def _no_dns(*a, **k):
        raise AssertionError("a support-section save must not resolve DNS")

    monkeypatch.setattr("socket.getaddrinfo", _no_dns)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, support: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"support": support}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _get(seeded_app) -> dict:
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    return r.json()


def _overlay(seeded_app) -> dict:
    import os
    from pathlib import Path

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else {}


def test_support_is_editable_with_its_known_fields(seeded_app):
    body = _get(seeded_app)
    assert "support" in body["editable_sections"]
    fields = body["known_fields"]["support"]
    assert set(fields) == {
        "intake_url",
        "cutover_at",
        "retry_interval",
        "inbound",
        "pull_interval",
        "session_analysis_reports",
    }
    assert fields["retry_interval"]["kind"] == "int"
    assert fields["retry_interval"]["default"] == support_config.DEFAULT_RETRY_INTERVAL_SECONDS
    assert (fields["inbound"]["default"], fields["pull_interval"]["default"]) == ("push", 300)
    assert not any(spec.get("env_locked") for spec in fields.values())


def test_a_save_is_read_on_the_next_call_without_a_restart(seeded_app):
    support = {
        "intake_url": "https://intake.example.com/reports",
        "cutover_at": "2026-10-01",
        "retry_interval": 600,
        "inbound": "pull",
        "pull_interval": 120,
        "session_analysis_reports": "send",
    }
    r = seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"support": support}},
        headers=_auth(seeded_app["admin_token"]),
    )
    assert r.status_code == 200, r.text
    assert support_config.pull_interval_seconds() == 120
    assert switch_value("support_session_analysis_reports") == "send"
    assert _overlay(seeded_app)["support"]["inbound"] == "pull"
    assert support_config.intake_url() == "https://intake.example.com/reports"
    assert support_config.cutover_at() is not None
    assert support_config.cutover_at().isoformat().startswith("2026-10-01")
    assert support_config.retry_interval_seconds() == 600
    assert _overlay(seeded_app)["support"]["intake_url"] == "https://intake.example.com/reports"


def test_the_section_is_classified_live(seeded_app):
    """The values are read per call and the scheduler re-derives the
    `support-sync` retry row every minute (#2855), so a save needs no restart."""
    r = _post(seeded_app, {"cutover_at": "2026-10-01"})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["support"] == "live"
    assert r.json()["restart_targets"] == []


@pytest.mark.parametrize("key", ["push_secret", "intake_secret"])
def test_a_secret_key_is_refused_and_points_at_the_vault(seeded_app, key):
    r = _post(seeded_app, {key: "s" * 40})
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert "support-secrets" in detail
    assert "AGNES_SUPPORT_PUSH_SECRET" in detail
    assert "support" not in _overlay(seeded_app)


@pytest.mark.parametrize("value", ["", None])
def test_a_blank_secret_key_is_accepted_so_a_legacy_key_can_be_blanked(seeded_app, value):
    r = _post(seeded_app, {"push_secret": value})
    assert r.status_code == 200, r.text
    assert support_config.push_secret() == ""


def test_a_round_tripped_masked_secret_is_not_refused(seeded_app):
    """GET masks a secret-looking key to `***`; posting that sentinel back is
    scrubbed before validation, the same as every other section."""
    r = _post(seeded_app, {"push_secret": "***", "cutover_at": "2026-10-01"})
    assert r.status_code == 200, r.text
    assert "push_secret" not in _overlay(seeded_app)["support"]


def test_an_unknown_key_is_refused(seeded_app):
    r = _post(seeded_app, {"intake_urll": "https://intake.example.com"})
    assert r.status_code == 422
    assert "intake_urll" in r.json()["detail"]


@pytest.mark.parametrize(
    "url",
    ["http://intake.example.com/x", "https://", "intake.example.com", "https://h.example.com:bad/x"],
)
def test_an_intake_url_the_sender_would_refuse_is_refused_at_save(seeded_app, url):
    r = _post(seeded_app, {"intake_url": url})
    assert r.status_code == 422, r.text
    assert "support.intake_url" in r.json()["detail"]
    assert "support" not in _overlay(seeded_app)


def test_the_save_check_is_structural_and_never_resolves_the_host(seeded_app):
    """Same rule as `intake_url_is_usable`: an unreachable or private host is
    an outage the send path refuses (src/net/ssrf_safe_client), not a
    misconfiguration a save can judge. The autouse fixture fails the test if
    anything resolves DNS."""
    r = _post(seeded_app, {"intake_url": "https://tracker.internal.example/x", "retry_interval": 600})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("value", ["last tuesday", "2026-13-01"])
def test_an_unparseable_cutover_is_refused(seeded_app, value):
    r = _post(seeded_app, {"cutover_at": value})
    assert r.status_code == 422
    assert "support.cutover_at" in r.json()["detail"]


@pytest.mark.parametrize("value", [0, -5, 59, "900", True, 1.5])
def test_a_retry_interval_the_resolver_would_drop_is_refused(seeded_app, value):
    r = _post(seeded_app, {"retry_interval": value})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("value", [61, 90, 959])
def test_a_retry_interval_between_whole_minutes_is_refused(seeded_app, value):
    """The scheduler rounds up to whole minutes, so 61 would run every 2m:
    refuse it rather than store a cadence that never takes effect."""
    r = _post(seeded_app, {"retry_interval": value})
    assert r.status_code == 422, r.text
    assert "multiple of 60" in r.json()["detail"]


@pytest.mark.parametrize(
    ("key", "value"),
    [("inbound", "poll"), ("pull_interval", 59), ("pull_interval", 90), ("session_analysis_reports", "always")],
)
def test_an_unusable_pull_setting_is_refused(seeded_app, key, value):
    r = _post(seeded_app, {key: value})
    assert r.status_code == 422, r.text
    assert f"support.{key}" in r.json()["detail"]


@pytest.mark.parametrize("value", [60, 120, 3600])
def test_a_whole_minute_retry_interval_is_accepted(seeded_app, value):
    assert _post(seeded_app, {"retry_interval": value}).status_code == 200


def test_empty_values_clear_and_are_accepted(seeded_app):
    assert _post(seeded_app, {"intake_url": "https://intake.example.com/x"}).status_code == 200
    r = _post(seeded_app, {"intake_url": "", "cutover_at": "", "retry_interval": None})
    assert r.status_code == 200, r.text
    assert support_config.intake_url() == ""


@pytest.mark.parametrize(
    ("key", "env", "value", "patch_value"),
    [
        ("intake_url", "AGNES_SUPPORT_INTAKE_URL", "https://pinned.example.com/x", "https://other.example.com/x"),
        ("cutover_at", "AGNES_SUPPORT_CUTOVER_AT", "2026-01-01", "2026-10-01"),
        ("retry_interval", "AGNES_SUPPORT_RETRY_INTERVAL", "300", 600),
    ],
)
def test_an_env_pinned_leaf_is_locked_and_refused(seeded_app, monkeypatch, key, env, value, patch_value):
    monkeypatch.setenv(env, value)
    spec = _get(seeded_app)["known_fields"]["support"][key]
    assert spec["env_locked"] is True
    assert spec["env_var"] == env
    assert str(spec["default"]) == value
    # And the section value the locked input renders is the pinned one, not
    # whatever instance.yaml holds under it.
    assert str(_get(seeded_app)["sections"]["support"][key]) == value

    r = _post(seeded_app, {key: patch_value})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "field_locked_by_deployment"
    assert detail["env_var"] == env


def test_a_blank_env_value_does_not_lock(seeded_app, monkeypatch):
    """`support_config._setting` reads a blank variable as unset, so the lock
    must too, or it would freeze a field the runtime reads from the file."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "   ")
    assert _get(seeded_app)["known_fields"]["support"]["intake_url"]["env_locked"] is False
    assert _post(seeded_app, {"intake_url": "https://intake.example.com/x"}).status_code == 200


def test_the_panel_renders_the_in_force_static_values_as_defaults(seeded_app, monkeypatch):
    """`collectSection` posts every rendered leaf: a registry literal would
    overwrite a static-only value on the next save of a sibling."""
    import app.instance_config as instance_config

    static = {"intake_url": "https://static.example.com/x", "cutover_at": "2026-01-01", "retry_interval": 120}
    real_get_value = instance_config.get_value

    def fake_get_value(*path, default=None):
        if path[0] == "support" and len(path) == 2:
            return static.get(path[1], default)
        return real_get_value(*path, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake_get_value)
    fields = _get(seeded_app)["known_fields"]["support"]
    assert fields["intake_url"]["default"] == "https://static.example.com/x"
    assert fields["cutover_at"]["default"] == "2026-01-01"
    assert fields["retry_interval"]["default"] == 120


def test_the_intake_url_is_a_lockable_credential_endpoint(seeded_app, monkeypatch):
    """The intake secret is sent to this host, so a deployment can pin it the
    way it pins the other credential endpoints (#2515)."""
    assert _post(seeded_app, {"intake_url": "https://admin.example.com/x"}).status_code == 200
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "support.intake_url=https://pinned.example.com/x")

    assert support_config.intake_url() == "https://pinned.example.com/x"
    field = _get(seeded_app)["known_fields"]["support"]["intake_url"]
    assert field["env_locked"] is True
    assert field["env_var"] == "AGNES_CONFIG_ENDPOINT_LOCKS"
    resp = _post(seeded_app, {"intake_url": "https://elsewhere.example.com/x"})
    assert resp.status_code == 409
    assert resp.json()["detail"]["error"] == "field_locked_by_deployment"


def test_the_pin_wins_over_the_environment_variable_and_the_panel_shows_it(seeded_app, monkeypatch):
    """Both are deployment-level, but the pin is what bounds where the secret may go."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://env.example.com/x")
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "support.intake_url=https://pinned.example.com/x")
    assert support_config.intake_url() == "https://pinned.example.com/x"
    body = _get(seeded_app)
    assert body["sections"]["support"]["intake_url"] == "https://pinned.example.com/x"
    assert body["known_fields"]["support"]["intake_url"]["env_var"] == "AGNES_CONFIG_ENDPOINT_LOCKS"


@pytest.mark.parametrize(
    ("static", "expected"),
    [
        ({"intake_url": "http://intake.example.com/x"}, {"intake_url": ""}),
        ({"intake_url": True}, {"intake_url": ""}),
        ({"cutover_at": "not-a-date"}, {"cutover_at": ""}),
        ({"cutover_at": True}, {"cutover_at": ""}),
        ({"retry_interval": "120"}, {"retry_interval": 120}),
        ({"retry_interval": 65}, {"retry_interval": 120}),
        ({"retry_interval": "soon"}, {"retry_interval": 900}),
    ],
)
def test_a_default_is_what_the_runtime_uses_and_never_fails_the_save(seeded_app, monkeypatch, static, expected):
    """A value the runtime reads (a string number, an off-minute interval) renders as
    the runtime reads it; one it cannot use renders blank, so posting it back saves."""
    import app.instance_config as instance_config

    real_get_value = instance_config.get_value

    def fake_get_value(*path, default=None):
        if path[0] == "support" and len(path) == 2:
            return static.get(path[1], default)
        return real_get_value(*path, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake_get_value)
    monkeypatch.setattr(support_config, "_get_value", fake_get_value)
    fields = _get(seeded_app)["known_fields"]["support"]
    for key, value in expected.items():
        assert fields[key]["default"] == value
    posted = {key: fields[key]["default"] for key in ("intake_url", "cutover_at", "retry_interval")}
    assert _post(seeded_app, posted).status_code == 200
