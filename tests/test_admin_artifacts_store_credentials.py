from __future__ import annotations

import threading
from typing import ClassVar

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app import instance_config as ic
from app.instance_config import ArtifactsStoreCredentials
from app.secrets_vault import _reset_ephemeral_key_for_tests
from tests._cli import CliRunner

_PATH = "/api/admin/artifacts/store-credentials"
_ACCESS = "AKIA-store-access-value"
_SECRET = "store-secret-value-do-not-leak"


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    for var in (
        "AGNES_ARTIFACTS_OBJECT_STORE_BUCKET",
        "AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV",
        "AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY_ENV",
    ):
        monkeypatch.delenv(var, raising=False)
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_every_route_requires_admin(seeded_app):
    c, h = seeded_app["client"], _auth(seeded_app["analyst_token"])
    assert c.get(_PATH, headers=h).status_code == 403
    assert c.put(_PATH, headers=h, json={"access_key": "a", "secret_key": "b"}).status_code == 403
    assert c.delete(_PATH, headers=h).status_code == 403


def test_status_reports_default_chain_when_nothing_is_set(seeded_app):
    r = seeded_app["client"].get(_PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert r.json() == {"access_key_set": False, "secret_key_set": False, "source": "default_chain"}


def test_put_stores_the_pair_and_never_returns_it(seeded_app):
    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    r = c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": _SECRET})
    assert r.status_code == 200
    assert r.json() == {"access_key_set": True, "secret_key_set": True, "source": "vault"}
    assert _ACCESS not in r.text and _SECRET not in r.text
    r = c.get(_PATH, headers=h)
    assert _ACCESS not in r.text and _SECRET not in r.text
    assert r.json()["source"] == "vault"
    creds = ic.artifacts_object_store_credentials()
    assert (creds.source, creds.access_key, creds.secret_key) == ("vault", _ACCESS, _SECRET)


def test_put_refuses_an_empty_value(seeded_app):
    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": "  "}).status_code == 400
    assert c.put(_PATH, headers=h, json={"access_key": "", "secret_key": _SECRET}).status_code == 400
    assert c.get(_PATH, headers=h).json()["access_key_set"] is False


def test_status_reports_a_partial_vault_pair_as_invalid(seeded_app):
    from src.repositories import system_secrets_repo

    system_secrets_repo().upsert(ic.ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME, _ACCESS)
    r = seeded_app["client"].get(_PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.json() == {"access_key_set": True, "secret_key_set": False, "source": "invalid"}


def test_delete_clears_both_rows(seeded_app):
    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": _SECRET})
    assert c.delete(_PATH, headers=h).status_code == 204
    assert c.get(_PATH, headers=h).json() == {
        "access_key_set": False,
        "secret_key_set": False,
        "source": "default_chain",
    }


def test_audit_rows_never_carry_a_value(seeded_app):
    from src.repositories import audit_repo

    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": _SECRET})
    c.get(_PATH, headers=h)
    c.delete(_PATH, headers=h)
    for action in (
        "artifact.store_credentials.set",
        "artifact.store_credentials.read",
        "artifact.store_credentials.clear",
    ):
        rows, _ = audit_repo().query(action=action, limit=20)
        assert len(rows) == 1, action
        assert _ACCESS not in str(rows[0]) and _SECRET not in str(rows[0])


class _FailingSecrets:
    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def upsert_many(self, values):
        raise RuntimeError("database went away")

    def delete_many(self, names):
        raise RuntimeError("database went away")


def test_a_failed_write_answers_500_and_leaves_the_previous_pair(seeded_app, monkeypatch):
    import app.api.artifacts_store_credentials_admin as endpoint
    from src.repositories import system_secrets_repo

    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": _SECRET}).status_code == 200
    real = system_secrets_repo()
    monkeypatch.setattr(endpoint, "system_secrets_repo", lambda: _FailingSecrets(real))
    r = c.put(_PATH, headers=h, json={"access_key": "new-access", "secret_key": "new-secret"})
    assert r.status_code == 500
    assert r.json()["detail"] == {"error": "store_credentials_write_failed"}
    assert "new-secret" not in r.text
    assert c.delete(_PATH, headers=h).status_code == 500
    assert (real.get(ic.ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME), real.get(ic.ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME)) == (
        _ACCESS,
        _SECRET,
    )


def test_audit_records_rotation_and_whether_a_clear_removed_anything(seeded_app):
    from src.repositories import audit_repo

    c, h = seeded_app["client"], _auth(seeded_app["admin_token"])
    c.put(_PATH, headers=h, json={"access_key": _ACCESS, "secret_key": _SECRET})
    c.put(_PATH, headers=h, json={"access_key": "rotated-access", "secret_key": "rotated-secret"})
    c.delete(_PATH, headers=h)
    c.delete(_PATH, headers=h)
    sets, _ = audit_repo().query(action="artifact.store_credentials.set", limit=20)
    clears, _ = audit_repo().query(action="artifact.store_credentials.clear", limit=20)
    assert sorted(str(r).count("'rotated': True") + str(r).count('"rotated": true') for r in sets) == [0, 1]
    assert sorted(str(r).count("'existed': True") + str(r).count('"existed": true') for r in clears) == [0, 1]


@pytest.mark.parametrize(("backend", "source"), [("gcs", "adc"), ("local", "none"), ("nope", "not_configured")])
def test_status_source_follows_the_active_backend(seeded_app, monkeypatch, backend, source):
    from src.artifacts import store

    def unresolvable():
        raise store.ArtifactsStoreUnavailable("not configured in this test")

    monkeypatch.setattr(ic, "artifacts_object_store_backend", lambda: backend)
    monkeypatch.setattr(store, "resolve_store", unresolvable)
    r = seeded_app["client"].get(_PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.json()["source"] == source


def _yaml(values: dict):
    def _get_value(*keys, default=None):
        node = values
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    return _get_value


def _source_and_pair(creds: ArtifactsStoreCredentials) -> tuple:
    return creds.source, creds.access_key, creds.secret_key


@pytest.fixture
def legacy_env(monkeypatch):
    monkeypatch.setattr(
        ic,
        "get_value",
        _yaml({"artifacts": {"object_store": {"access_key_env": "PUB_AK", "secret_key_env": "PUB_SK"}}}),
    )
    monkeypatch.setenv("PUB_AK", "env-ak")
    monkeypatch.setenv("PUB_SK", "env-sk")


def test_vault_pair_wins_over_the_legacy_env(monkeypatch, legacy_env):
    monkeypatch.setattr(ic, "_artifacts_store_vault_pair", lambda: ("vault-ak", "vault-sk"))
    assert _source_and_pair(ic.artifacts_object_store_credentials()) == ("vault", "vault-ak", "vault-sk")
    assert ic.artifacts_object_store_credential_source() == "vault"


def test_legacy_env_applies_while_the_vault_is_empty(monkeypatch, legacy_env):
    monkeypatch.setattr(ic, "_artifacts_store_vault_pair", lambda: (None, None))
    assert _source_and_pair(ic.artifacts_object_store_credentials()) == ("legacy_env", "env-ak", "env-sk")


@pytest.mark.parametrize("pair", [("vault-ak", None), (None, "vault-sk")])
def test_a_partial_vault_pair_is_invalid_never_mixed_with_the_env(monkeypatch, legacy_env, pair):
    monkeypatch.setattr(ic, "_artifacts_store_vault_pair", lambda: pair)
    assert _source_and_pair(ic.artifacts_object_store_credentials()) == ("invalid", None, None)


def test_default_chain_when_nothing_is_set(monkeypatch):
    monkeypatch.setattr(ic, "get_value", _yaml({}))
    monkeypatch.setattr(ic, "_artifacts_store_vault_pair", lambda: (None, None))
    assert _source_and_pair(ic.artifacts_object_store_credentials()) == ("default_chain", None, None)


def test_an_unreadable_vault_is_invalid_instead_of_raising(monkeypatch, legacy_env):
    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.system_secrets_repo", _boom)
    assert ic.artifacts_object_store_credential_source() == "invalid"


class _PairOnlyRepo:
    def __init__(self, rows: dict):
        self.rows = rows
        self.calls: list[list[str]] = []

    def get_many(self, names):
        self.calls.append(list(names))
        return {n: self.rows[n] for n in names if n in self.rows}

    def get(self, name):
        raise AssertionError("the pair must be read in one statement")

    def has(self, name):
        raise AssertionError("the pair must be read in one statement")


def test_the_vault_pair_is_read_in_one_statement(monkeypatch):
    repo = _PairOnlyRepo(
        {ic.ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME: "ak", ic.ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME: "sk"}
    )
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: repo)
    assert ic._artifacts_store_vault_read() == ("ak", "sk")
    assert len(repo.calls) == 1


def test_an_undecryptable_vault_row_reads_as_unreadable(monkeypatch):
    repo = _PairOnlyRepo(
        {ic.ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME: None, ic.ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME: "sk"}
    )
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: repo)
    assert ic._artifacts_store_vault_read() is None


def test_an_absent_vault_pair_reads_as_unset(monkeypatch):
    repo = _PairOnlyRepo({})
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: repo)
    assert ic._artifacts_store_vault_read() == (None, None)


def test_credentials_repr_never_shows_a_value():
    text = repr(ArtifactsStoreCredentials("vault", _ACCESS, _SECRET))
    assert _ACCESS not in text and _SECRET not in text


class _FakeS3Store:
    built: ClassVar[list[dict]] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        _FakeS3Store.built.append(kwargs)


@pytest.fixture
def fake_store(monkeypatch):
    from src import object_store
    from src.artifacts import store

    _FakeS3Store.built = []
    monkeypatch.setattr(object_store, "S3ObjectStore", _FakeS3Store)
    monkeypatch.setattr(object_store, "boto3", object())
    store.reset_artifacts_object_store_cache()
    settings = {
        "backend": "s3",
        "bucket": "blobs",
        "prefix": "agnes/artifacts",
        "endpoint_url": None,
        "region": None,
    }
    creds = {"value": ArtifactsStoreCredentials("vault", "ak-1", "sk-1")}
    monkeypatch.setattr(ic, "artifacts_object_store_config", lambda: dict(settings))
    monkeypatch.setattr(ic, "artifacts_object_store_credentials", lambda: creds["value"])
    yield store, settings, creds
    store.reset_artifacts_object_store_cache()


def test_store_is_reused_while_nothing_changes(fake_store):
    store, _, _ = fake_store
    first = store.artifacts_object_store()
    assert store.artifacts_object_store() is first
    assert len(_FakeS3Store.built) == 1


def test_store_rebuilds_when_the_key_pair_rotates(fake_store):
    store, _, creds = fake_store
    first = store.artifacts_object_store()
    creds["value"] = ArtifactsStoreCredentials("vault", "ak-1", "sk-2")
    second = store.artifacts_object_store()
    assert second is not first
    assert second.kwargs["secret_key"] == "sk-2"
    assert first.kwargs["secret_key"] == "sk-1"
    assert store.artifacts_object_store() is second


@pytest.mark.parametrize(
    ("key", "value"),
    [("bucket", "other"), ("endpoint_url", "https://s3.example.com"), ("region", "eu-1"), ("prefix", "p")],
)
def test_store_rebuilds_when_a_setting_changes(fake_store, key, value):
    store, settings, _ = fake_store
    first = store.artifacts_object_store()
    settings[key] = value
    assert store.artifacts_object_store() is not first


def test_store_refuses_invalid_credentials(fake_store):
    store, _, creds = fake_store
    creds["value"] = ArtifactsStoreCredentials("invalid")
    with pytest.raises(store.ArtifactsStoreUnavailable):
        store.artifacts_object_store()


def test_store_refuses_an_unknown_backend(fake_store):
    store, settings, _ = fake_store
    settings["backend"] = "carrier-pigeon"
    with pytest.raises(store.ArtifactsStoreUnavailable):
        store.artifacts_object_store()


def test_store_unavailable_without_a_bucket(monkeypatch):
    from src.artifacts import store

    monkeypatch.setattr(ic, "artifacts_object_store_config", lambda: None)
    with pytest.raises(store.ArtifactsStoreUnavailable):
        store.artifacts_object_store()


def test_concurrent_callers_build_the_store_once(fake_store):
    store, _, _ = fake_store
    results = []
    barrier = threading.Barrier(8)

    def _call():
        barrier.wait()
        results.append(store.artifacts_object_store())

    threads = [threading.Thread(target=_call) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(_FakeS3Store.built) == 1
    assert all(r is results[0] for r in results)


def test_admin_validation_accepts_endpoint_and_region():
    from app.api.admin import _validate_artifacts_section

    _validate_artifacts_section(
        {"artifacts": {"object_store": {"endpoint_url": "https://s3.example.com", "region": ""}}}
    )


@pytest.mark.parametrize(
    "object_store",
    [
        {"bucket": "elsewhere"},
        {"prefix": "other/prefix"},
        {"access_key_env": "X"},
        {"secret_key_env": "Y"},
        {"backend": "s3"},
        {"region": 3},
        {"endpoint_url": "ftp://s3.example.com"},
        None,
    ],
)
def test_admin_validation_refuses_everything_else(object_store):
    from app.api.admin import _validate_artifacts_section

    with pytest.raises(HTTPException) as exc:
        _validate_artifacts_section({"artifacts": {"object_store": object_store}})
    assert exc.value.status_code == 422


def test_object_store_keys_are_declared_for_the_server_config_panel():
    from app.api.admin import _KNOWN_FIELDS, _PARTIAL_SECTION_LEAVES

    fields = _KNOWN_FIELDS["artifacts"]["object_store"]["fields"]
    assert set(fields) == {"endpoint_url", "region"}
    assert all(spec["kind"] == "string" for spec in fields.values())
    for key in fields:
        assert ("object_store", key) in _PARTIAL_SECTION_LEAVES["artifacts"]


def _resp(status_code: int, body: dict | None = None):
    from unittest.mock import MagicMock

    m = MagicMock()
    m.status_code = status_code
    m.json.return_value = body or {}
    m.text = ""
    return m


def test_cli_set_reads_two_lines_from_stdin_and_never_prints_them(monkeypatch):
    from cli.commands.admin_artifacts import admin_artifacts_app

    captured = {}

    def _fake_put(path, json=None, **kw):
        captured["path"], captured["json"] = path, json
        return _resp(200, {"access_key_set": True, "secret_key_set": True, "source": "vault"})

    monkeypatch.setattr("cli.commands.admin_artifacts.api_put", _fake_put)
    result = CliRunner().invoke(admin_artifacts_app, ["store-credentials", "set"], input=f"{_ACCESS}\n{_SECRET}\n")
    assert result.exit_code == 0, result.output
    assert captured == {"path": _PATH, "json": {"access_key": _ACCESS, "secret_key": _SECRET}}
    assert _ACCESS not in result.output and _SECRET not in result.output
    assert "source=vault" in result.output


def test_cli_set_uses_hidden_prompts_on_a_tty(monkeypatch):
    import typer

    from cli.commands import admin_artifacts

    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    hidden = []

    def _fake_prompt(text, hide_input=False, **kw):
        hidden.append(hide_input)
        return "value"

    monkeypatch.setattr(typer, "prompt", _fake_prompt)
    assert admin_artifacts._read_store_key_pair() == ("value", "value")
    assert hidden == [True, True]


def test_cli_set_refuses_a_missing_secret_key(monkeypatch):
    from cli.commands.admin_artifacts import admin_artifacts_app

    monkeypatch.setattr("cli.commands.admin_artifacts.api_put", lambda *a, **k: pytest.fail("must not call"))
    result = CliRunner().invoke(admin_artifacts_app, ["store-credentials", "set"], input=f"{_ACCESS}\n")
    assert result.exit_code == 2


def test_cli_has_no_flag_that_takes_a_key():
    from cli.commands.admin_artifacts import admin_artifacts_app

    result = CliRunner().invoke(admin_artifacts_app, ["store-credentials", "set", "--secret-key", "x"])
    assert result.exit_code != 0
    assert "no such option" in (result.output or "").lower()


def test_cli_status_and_clear(monkeypatch):
    from cli.commands.admin_artifacts import admin_artifacts_app

    monkeypatch.setattr(
        "cli.commands.admin_artifacts.api_get",
        lambda path, **kw: _resp(200, {"access_key_set": False, "secret_key_set": False, "source": "legacy_env"}),
    )
    monkeypatch.setattr("cli.commands.admin_artifacts.api_delete", lambda path, **kw: _resp(204))
    runner = CliRunner()
    status = runner.invoke(admin_artifacts_app, ["store-credentials", "status"])
    assert status.exit_code == 0 and "source=legacy_env" in status.output
    cleared = runner.invoke(admin_artifacts_app, ["store-credentials", "clear"])
    assert cleared.exit_code == 0, cleared.output


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
def test_cli_store_probe_posts_and_exits_on_failure(monkeypatch, ok, exit_code):
    from cli.commands.admin_artifacts import admin_artifacts_app

    posted = []
    body = {"ok": ok, "backend": "s3", "bucket": "b", "credential_source": "vault", "error": None if ok else "auth"}
    monkeypatch.setattr(
        "cli.commands.admin_artifacts.api_post", lambda path, **kw: posted.append(path) or _resp(200, body)
    )
    result = CliRunner().invoke(admin_artifacts_app, ["store-probe"])
    assert result.exit_code == exit_code, result.output
    assert posted == ["/api/admin/artifacts/store-probe"]
    assert f"ok={ok}" in result.output
