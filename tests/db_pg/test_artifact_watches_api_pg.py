"""Artifact watches over HTTP — what the routes add to the service rules
(``tests/db_pg/test_artifact_watches_pg.py``): the read gate, privacy toward
the owner, the admin-only ``?all=true``, the once-shown secret, the typed 501
on DuckDB and the audit rows.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    import src.artifacts.watches as w

    monkeypatch.setattr(w, "validate_url", lambda url: None)


def _create(c, tok, **extra) -> dict:
    body = {"markdown": "# Travel policy\n\nv1", "instance_audience": "everyone", **extra}
    r = c.post("/api/artifacts", json=body, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _channel(c, tok, name="hook") -> dict:
    r = c.post(
        "/api/me/artifact-watch-channels",
        json={"name": name, "target_kind": "url", "url": "https://example.com/hook"},
        headers=tok,
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.pg_only
def test_a_reader_watches_through_their_channel_and_the_owner_sees_nothing(state_backend, seeded_app_both):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)

    ch = _channel(c, reader)
    assert ch["secret"].startswith("whsec_") and "signing_key" not in ch
    listed = c.get("/api/me/artifact-watch-channels", headers=reader).json()
    assert [x["name"] for x in listed["data"]] == ["hook"] and "secret" not in listed["data"][0]
    assert listed["surfaces"]["agnes"] is True and listed["max_channels"] == 20

    made = c.post(f"/api/artifacts/{pub['id']}/watches", json={"channel": "hook"}, headers=reader)
    assert made.status_code == 201, made.text
    watch = made.json()
    assert watch["events"] == ["version"] and watch["channel_name"] == "hook"

    mine = c.get(f"/api/artifacts/{pub['id']}/watches", headers=reader).json()
    assert mine["scope"] == "own" and [x["id"] for x in mine["data"]] == [watch["id"]]
    assert c.get(f"/api/artifacts/{pub['id']}/watches", headers=owner).json()["data"] == []
    everything = c.get("/api/me/artifact-watches", headers=reader).json()["data"]
    assert everything[0]["artifact_title"] == "Travel policy"

    assert c.delete(f"/api/artifacts/{pub['id']}/watches/{watch['id']}", headers=owner).status_code == 404
    assert c.delete(f"/api/artifacts/{pub['id']}/watches/{watch['id']}", headers=reader).status_code == 204


@pytest.mark.pg_only
def test_all_watches_is_admin_only(state_backend, seeded_app_both):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    admin = _auth(seeded_app_both["admin_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    _channel(c, reader)
    c.post(f"/api/artifacts/{pub['id']}/watches", json={"channel": "hook"}, headers=reader)

    assert c.get(f"/api/artifacts/{pub['id']}/watches?all=true", headers=owner).status_code == 403
    listed = c.get(f"/api/artifacts/{pub['id']}/watches?all=true", headers=admin)
    assert listed.status_code == 200 and listed.json()["scope"] == "all" and len(listed.json()["data"]) == 1


@pytest.mark.pg_only
def test_an_artifact_the_caller_cannot_read_is_404(state_backend, seeded_app_both):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    stranger = _auth(_other_user(state_backend))
    pub = _create(c, owner, instance_audience="shared")
    _channel(c, stranger)
    r = c.post(f"/api/artifacts/{pub['id']}/watches", json={"channel": "hook"}, headers=stranger)
    assert r.status_code == 404


@pytest.mark.pg_only
def test_channel_errors_are_typed(state_backend, seeded_app_both, monkeypatch):
    import src.artifacts.watches as w

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    monkeypatch.setattr(w, "agent_profiles_enabled", lambda: False)
    r = c.post(
        "/api/me/artifact-watch-channels",
        json={"name": "bot", "target_kind": "agent", "agent": "x", "instruction": "Assess."},
        headers=tok,
    )
    assert r.status_code == 409 and r.json()["detail"]["error"] == "agent_profiles_disabled"
    _channel(c, tok)
    dup = c.post(
        "/api/me/artifact-watch-channels",
        json={"name": "hook", "target_kind": "url", "url": "https://example.com/x"},
        headers=tok,
    )
    assert dup.status_code == 409 and dup.json()["detail"]["error"] == "channel_exists"
    assert c.patch("/api/me/artifact-watch-channels/nope", json={"active": False}, headers=tok).status_code == 404


@pytest.mark.pg_only
def test_update_test_and_delete_a_channel_with_audit_rows(state_backend, seeded_app_both, monkeypatch, pg_engine):
    import src.artifacts.watches as w

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    ch = _channel(c, tok)
    upd = c.patch(f"/api/me/artifact-watch-channels/{ch['id']}", json={"digest_minutes": 0}, headers=tok)
    assert upd.status_code == 200 and upd.json()["digest_minutes"] == 0
    monkeypatch.setattr(w, "post_signed", lambda url, key, body, extra_headers=None: 200)
    tested = c.post("/api/me/artifact-watch-channels/hook/test", headers=tok)
    assert tested.status_code == 200 and tested.json()["ok"] is True
    assert c.delete("/api/me/artifact-watch-channels/hook", headers=tok).status_code == 204

    with pg_engine.connect() as conn:
        actions = {
            r[0]
            for r in conn.execute(
                sa.text("SELECT action, params FROM audit_log WHERE action LIKE 'artifact.watch%'")
            ).all()
        }
        params = [
            str(r[0])
            for r in conn.execute(sa.text("SELECT params FROM audit_log WHERE action LIKE 'artifact.watch%'")).all()
        ]
    assert {
        "artifact.watch_channel.create",
        "artifact.watch_channel.update",
        "artifact.watch_channel.test",
        "artifact.watch_channel.delete",
    } <= actions
    assert not any("example.com" in p for p in params)  # the target never enters params


def _channel_edit(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "watch_channel_edit" else real(name))


@pytest.mark.pg_only
def test_a_url_channel_moves_to_a_new_url_and_keeps_its_id_watches_and_secret(
    state_backend, seeded_app_both, monkeypatch, pg_engine
):
    import src.artifacts.watches as w
    from app.chat.webhook_delivery import validate_and_resolve
    from src.repositories import artifact_watches_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    ch = _channel(c, reader)
    watch = c.post(f"/api/artifacts/{pub['id']}/watches", json={"channel": "hook"}, headers=reader).json()
    artifact_watches_repo().record_failure(ch["id"], "the receiver answered HTTP 410")
    path = f"/api/me/artifact-watch-channels/{ch['id']}"
    moved_to = "https://hooks.example.org/agnes-moved"

    _channel_edit(monkeypatch, False)
    off = c.patch(path, json={"url": moved_to}, headers=reader)
    assert off.status_code == 409 and off.json()["detail"]["error"] == "watch_channel_edit_disabled"

    _channel_edit(monkeypatch, True)
    assert c.patch(path, json={"url": moved_to}, headers=owner).status_code == 404
    moved = c.patch(path, json={"url": moved_to}, headers=reader)
    assert moved.status_code == 200, moved.text
    row = moved.json()
    assert row["id"] == ch["id"] and row["url"] == moved_to
    assert row.get("last_status") is None and row.get("last_error") is None
    stored = artifact_watches_repo().find_channel("other1", ch["id"])
    assert stored["signing_key"] == ch["secret"] and stored["failure_count"] == 0
    mine = c.get("/api/me/artifact-watches", headers=reader).json()["data"]
    assert [(x["id"], x["channel_id"]) for x in mine] == [(watch["id"], ch["id"])]

    sent: list = []
    monkeypatch.setattr(w, "post_signed", lambda url, key, body, extra_headers=None: sent.append((url, key)) or 200)
    assert c.post(f"{path}/test", headers=reader).json()["ok"] is True
    assert sent == [(moved_to, ch["secret"])]

    monkeypatch.setattr(w, "validate_url", validate_and_resolve)
    for refused in ("http://hooks.example.org/plain", "https://127.0.0.1/hook", " "):
        r = c.patch(path, json={"url": refused}, headers=reader)
        assert r.status_code == 400 and r.json()["detail"]["error"] == "invalid_content", (refused, r.text)
    assert c.get("/api/me/artifact-watch-channels", headers=reader).json()["data"][0]["url"] == moved_to

    with pg_engine.connect() as conn:
        params = " ".join(
            str(r[0])
            for r in conn.execute(
                sa.text("SELECT params FROM audit_log WHERE action = 'artifact.watch_channel.update'")
            ).all()
        )
    assert "url" in params and "example.org" not in params and "127.0.0.1" not in params


def test_duckdb_answers_the_typed_501(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("the DuckDB leg pins the typed 501")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/me/artifact-watch-channels", headers=tok)
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def _stub_webhook_io(monkeypatch, sent: list) -> None:
    from src.artifacts.service import ArtifactsService

    def _validate(url):
        if "internal" in url:
            raise ValueError("resolves to a private address")
        return "203.0.113.9"

    def _send(url, key, body, extra_headers=None):
        sent.append((url, key, body))
        return 204

    monkeypatch.setattr(ArtifactsService, "_webhook_url_validator", staticmethod(lambda: _validate))
    monkeypatch.setattr(ArtifactsService, "_webhook_sender", staticmethod(lambda: _send))


@pytest.mark.pg_only
def test_webhook_test_url_before_saving(state_backend, seeded_app_both, monkeypatch, pg_engine):
    """`POST .../webhooks/test-url`: manage-gated, SSRF-validated, signed
    with a throwaway key, audited without the URL."""
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    sent: list = []
    _stub_webhook_io(monkeypatch, sent)
    path = f"/api/artifacts/{pub['id']}/webhooks/test-url"

    ok = c.post(path, json={"url": "https://receiver.example.com/hook"}, headers=owner)
    assert ok.status_code == 200 and ok.json()["ok"] is True and ok.json()["status_code"] == 204
    url, key, body = sent[0]
    assert url == "https://receiver.example.com/hook" and key.startswith("whsec_") and body["kinds"] == ["test"]

    refused = c.post(path, json={"url": "https://internal.example.com"}, headers=owner)
    assert refused.status_code == 400 and refused.json()["detail"]["error"] == "invalid_content"
    assert c.post(path, json={"url": "https://receiver.example.com/hook"}, headers=reader).status_code == 403

    with pg_engine.connect() as conn:
        rows = conn.execute(sa.text("SELECT params FROM audit_log WHERE action = 'artifact.webhook.test_url'")).all()
    assert rows and not any("receiver.example.com" in str(r[0]) for r in rows)


@pytest.mark.pg_only
def test_webhook_test_url_is_capped_per_hour(state_backend, seeded_app_both, monkeypatch):
    import app.instance_config as ic

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    _stub_webhook_io(monkeypatch, [])
    real_limits = ic.artifacts_limits
    monkeypatch.setattr(ic, "artifacts_limits", lambda: {**real_limits(), "max_webhook_tests_per_hour": 2})
    path = f"/api/artifacts/{pub['id']}/webhooks/test-url"

    for _ in range(2):
        assert c.post(path, json={"url": "https://receiver.example.com/hook"}, headers=owner).status_code == 200
    capped = c.post(path, json={"url": "https://receiver.example.com/hook"}, headers=owner)
    assert capped.status_code == 429 and capped.json()["detail"]["error"] == "quota_exceeded"


@pytest.mark.pg_only
def test_watch_from_the_list_uses_the_default_channel(state_backend, seeded_app_both):
    """The list's Watch toggle posts no channel: the default is used, and a
    reader with none gets a typed 409 so the page can ask."""
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    path = f"/api/artifacts/{pub['id']}/watches"

    none = c.post(path, json={"events": ["version", "comment"]}, headers=reader)
    assert none.status_code == 409 and none.json()["detail"]["error"] == "no_default_channel"

    first = _channel(c, reader, name="first")
    second = _channel(c, reader, name="second")
    listed = c.get("/api/me/artifact-watch-channels", headers=reader).json()
    assert listed["default_channel_id"] == first["id"] and listed["surface_status"]["agnes"] == "ready"
    patched = c.patch(f"/api/me/artifact-watch-channels/{second['id']}", json={"is_default": True}, headers=reader)
    assert patched.status_code == 200 and patched.json()["is_default"] is True

    made = c.post(path, json={"events": ["version", "comment"]}, headers=reader)
    assert made.status_code == 201 and made.json()["channel_id"] == second["id"]


@pytest.mark.pg_only
def test_a_watch_refuses_retired_and_owner_only_kinds(state_backend, seeded_app_both, monkeypatch):
    import src.artifacts.watches as w

    monkeypatch.setattr(w, "manager_events_enabled", lambda: True)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    _channel(c, reader)
    for kind, status in (("feedback", 422), ("proposal", 422), ("read", 400), ("expiry", 400)):
        r = c.post(f"/api/artifacts/{pub['id']}/watches", json={"channel": "hook", "events": [kind]}, headers=reader)
        assert r.status_code == status, (kind, r.text)
    _channel(c, owner, name="mine")
    ok = c.post(
        f"/api/artifacts/{pub['id']}/watches",
        json={"channel": "mine", "events": ["version", "comment", "read", "expiry"]},
        headers=owner,
    )
    assert ok.status_code == 201, ok.text


@pytest.mark.pg_only
def test_changing_a_watch_keeps_it_and_the_kinds_it_already_has(state_backend, seeded_app_both, monkeypatch):
    import src.artifacts.watches as w

    monkeypatch.setattr(w, "manager_events_enabled", lambda: True)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    pub = _create(c, owner)
    _channel(c, owner, name="mine")
    made = c.post(
        f"/api/artifacts/{pub['id']}/watches",
        json={"channel": "mine", "events": ["version", "read"]},
        headers=owner,
    ).json()
    path = f"/api/artifacts/{pub['id']}/watches/{made['id']}"

    monkeypatch.setattr(w, "manager_events_enabled", lambda: False)
    kept = c.patch(path, json={"events": ["comment", "read"]}, headers=owner)
    assert kept.status_code == 200, kept.text
    assert kept.json()["id"] == made["id"] and kept.json()["events"] == ["comment", "read"]
    assert c.patch(path, json={"events": ["comment", "read", "expiry"]}, headers=owner).status_code == 400
    assert c.patch(path, json={"events": ["comment"]}, headers=reader).status_code == 404


_CREDENTIAL = "Bearer synthetic-test-credential-4722"


@pytest.fixture
def vault_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


@pytest.mark.pg_only
def test_a_channel_auth_header_is_set_replaced_and_cleared_without_ever_being_returned(
    state_backend, seeded_app_both, monkeypatch, pg_engine, vault_key, caplog
):
    import src.artifacts.watches as w

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    path = "/api/me/artifact-watch-channels"
    made = c.post(
        path,
        json={
            "name": "hook",
            "target_kind": "url",
            "url": "https://example.com/hook",
            "auth_header": {"name": "Authorization", "value": _CREDENTIAL},
        },
        headers=tok,
    )
    assert made.status_code == 201, made.text
    assert made.json()["auth_header_name"] == "Authorization" and made.json()["auth_header_set"] is True
    listed = c.get(path, headers=tok)
    assert _CREDENTIAL not in made.text + listed.text and "auth_header_value_enc" not in listed.text
    assert listed.json()["data"][0]["auth_header_set"] is True

    sent: list = []
    monkeypatch.setattr(w, "post_signed", lambda url, key, body, extra_headers=None: sent.append(extra_headers) or 200)
    assert c.post(f"{path}/hook/test", headers=tok).json()["ok"] is True
    assert sent == [{"Authorization": _CREDENTIAL}]

    kept = c.patch(f"{path}/hook", json={"digest_minutes": 5}, headers=tok)
    assert kept.json()["auth_header_set"] is True
    replaced = c.patch(
        f"{path}/hook", json={"auth_header": {"name": "X-Api-Key", "value": "synthetic-replacement-4722"}}, headers=tok
    )
    assert replaced.json()["auth_header_name"] == "X-Api-Key"
    c.post(f"{path}/hook/test", headers=tok)
    assert sent[-1] == {"X-Api-Key": "synthetic-replacement-4722"}
    _channel_edit(monkeypatch, True)
    unsealed = c.patch(f"{path}/hook", json={"url": "https://example.com/moved"}, headers=tok)
    assert unsealed.status_code == 409 and unsealed.json()["detail"]["error"] == "auth_header_reentry_required"
    resealed = c.patch(
        f"{path}/hook",
        json={
            "url": "https://example.com/moved",
            "auth_header": {"name": "X-Api-Key", "value": "synthetic-moved-4722"},
        },
        headers=tok,
    )
    assert resealed.status_code == 200 and resealed.json()["url"] == "https://example.com/moved"
    c.post(f"{path}/hook/test", headers=tok)
    assert sent[-1] == {"X-Api-Key": "synthetic-moved-4722"}
    cleared = c.patch(f"{path}/hook", json={"auth_header": None}, headers=tok)
    assert cleared.json()["auth_header_set"] is False and cleared.json()["auth_header_name"] is None
    c.post(f"{path}/hook/test", headers=tok)
    assert sent[-1] is None

    _channel(c, tok, name="other")
    bad = c.patch(
        f"{path}/other",
        json={"is_default": True, "auth_header": {"name": "X-Agnes-Signature", "value": "v"}},
        headers=tok,
    )
    assert bad.status_code == 422 and bad.json()["detail"]["error"] == "invalid_auth_header"
    assert c.get(path, headers=tok).json()["default_channel_id"] == made.json()["id"]
    assert _CREDENTIAL not in caplog.text
    with pg_engine.connect() as conn:
        params = " ".join(str(r[0]) for r in conn.execute(sa.text("SELECT params FROM audit_log")))
    assert _CREDENTIAL not in params and "synthetic-replacement-4722" not in params
    assert "synthetic-moved-4722" not in params


@pytest.mark.pg_only
def test_an_auth_header_is_refused_on_an_agent_channel_and_without_a_vault_key(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    path = "/api/me/artifact-watch-channels"
    header = {"name": "Authorization", "value": _CREDENTIAL}
    agent = c.post(
        path,
        json={"name": "bot", "target_kind": "agent", "agent": "x", "instruction": "Assess.", "auth_header": header},
        headers=tok,
    )
    assert agent.status_code == 422 and agent.json()["detail"]["error"] == "invalid_auth_header"

    monkeypatch.delenv("AGNES_VAULT_KEY", raising=False)
    nokey = c.post(
        path,
        json={"name": "hook", "target_kind": "url", "url": "https://example.com/hook", "auth_header": header},
        headers=tok,
    )
    assert nokey.status_code == 409 and nokey.json()["detail"]["error"] == "vault_key_not_configured"
    assert _CREDENTIAL not in nokey.text
    assert c.get(path, headers=tok).json()["data"] == []


@pytest.mark.pg_only
def test_a_webhook_auth_header_is_listed_by_name_only(state_backend, seeded_app_both, monkeypatch, vault_key):
    from src.artifacts.service import ArtifactsService

    monkeypatch.setattr(ArtifactsService, "_webhook_url_validator", staticmethod(lambda: lambda url: "203.0.113.9"))
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _create(c, owner)
    path = f"/api/artifacts/{pub['id']}/webhooks"

    made = c.post(
        path,
        json={
            "url": "https://receiver.example.com/hook",
            "auth_header": {"name": "Authorization", "value": _CREDENTIAL},
        },
        headers=owner,
    )
    assert made.status_code == 201, made.text
    listed = c.get(path, headers=owner)
    assert _CREDENTIAL not in made.text + listed.text
    row = listed.json()["data"][0]
    assert row["auth_header_name"] == "Authorization" and row["auth_header_set"] is True

    sent: list = []
    monkeypatch.setattr(
        ArtifactsService,
        "_webhook_sender",
        staticmethod(lambda: lambda url, key, body, extra_headers=None: sent.append(extra_headers) or 204),
    )
    assert c.post(f"{path}/{row['id']}/test", headers=owner).json()["ok"] is True
    assert sent == [{"Authorization": _CREDENTIAL}]
