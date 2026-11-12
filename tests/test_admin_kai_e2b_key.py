from __future__ import annotations

import io

import pytest
from cryptography.fernet import Fernet

from app import kai_e2b_key
from app.secrets_vault import _reset_ephemeral_key_for_tests
from scripts import kai_e2b_key as cli

PATH = "/api/admin/kai/e2b-key"
VALUE = "e2b_abc123"


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


@pytest.fixture(autouse=True)
def _postgres_app_state(monkeypatch):
    from app.api import admin_kai_e2b_key

    monkeypatch.setattr(admin_kai_e2b_key, "use_pg", lambda: True)


@pytest.fixture
def overlay_dir(seeded_app, tmp_path, monkeypatch):
    from app.instance_config import reset_cache

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STATE_DIR", raising=False)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    reset_cache()
    yield tmp_path / "state"
    reset_cache()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("method", ["get", "put", "delete"])
def test_every_verb_requires_admin(seeded_app, method):
    kwargs = {"json": {"value": VALUE}} if method == "put" else {}
    r = getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["analyst_token"]), **kwargs)
    assert r.status_code == 403


def test_absent_by_default(seeded_app):
    r = seeded_app["client"].get(PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert r.json() == {"has_value": False, "domain": ""}


def test_set_is_never_returned(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": VALUE})
    assert r.status_code == 204
    assert VALUE not in r.text
    r = client.get(PATH, headers=admin)
    assert r.json()["has_value"] is True
    assert "abc123" not in r.text
    assert kai_e2b_key.read() == VALUE


def test_on_the_duckdb_backend_the_write_is_refused_and_stores_nothing(seeded_app, monkeypatch):
    from app.api import admin_kai_e2b_key
    from src import repositories

    monkeypatch.setattr(admin_kai_e2b_key, "use_pg", repositories.use_pg)
    assert repositories.use_pg() is False
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": VALUE})
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"
    assert "abc123" not in r.text
    assert kai_e2b_key.read() is None
    assert client.get(PATH, headers=admin).json()["has_value"] is False
    assert client.delete(PATH, headers=admin).status_code == 204


def test_on_the_duckdb_backend_the_domain_write_is_refused_and_writes_nothing(seeded_app, overlay_dir, monkeypatch):
    from app.api import admin_kai_e2b_key
    from src import repositories

    monkeypatch.setattr(admin_kai_e2b_key, "use_pg", repositories.use_pg)
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(DOMAIN_PATH, headers=admin, json={"domain": "e2b-juliett.dev"})
    assert r.status_code == 501, r.text
    assert r.json()["error"] == "requires_postgres_backend"
    assert not (overlay_dir / "instance.yaml").exists()
    assert client.get(PATH, headers=admin).json()["domain"] == ""


def test_an_empty_value_is_refused(seeded_app):
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": "  "})
    assert r.status_code == 400


@pytest.mark.parametrize("value", ["e2b_abc\nFOO=1", "e2b_a=b", "sk-123", "e2b_ "])
def test_a_malformed_value_is_refused_and_stores_nothing(seeded_app, value):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    r = client.put(PATH, headers=admin, json={"value": value})
    assert r.status_code == 422, r.text
    assert "FOO" not in r.text
    assert client.get(PATH, headers=admin).json()["has_value"] is False


def test_without_a_vault_key_the_write_is_refused(seeded_app, monkeypatch):
    from app.secrets_vault import VaultKeyNotConfiguredError
    from src.repositories import system_secrets_repo

    repo = system_secrets_repo()

    def _refuse(*a, **k):
        raise VaultKeyNotConfiguredError("no key")

    monkeypatch.setattr(type(repo), "upsert", _refuse)
    r = seeded_app["client"].put(PATH, headers=_auth(seeded_app["admin_token"]), json={"value": VALUE})
    assert r.status_code == 409
    assert "vault_key_not_configured" in r.text


def test_delete_clears(seeded_app):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put(PATH, headers=admin, json={"value": VALUE})
    assert client.delete(PATH, headers=admin).status_code == 204
    assert client.get(PATH, headers=admin).json()["has_value"] is False


@pytest.mark.parametrize(
    ("method", "action"),
    [("put", "kai.e2b_key.set"), ("delete", "kai.e2b_key.clear"), ("get", "kai.e2b_key.read")],
)
def test_every_verb_is_audited_without_the_value(seeded_app, method, action):
    from src.repositories import audit_repo

    kwargs = {"json": {"value": "e2b_supersecretvalue"}} if method == "put" else {}
    getattr(seeded_app["client"], method)(PATH, headers=_auth(seeded_app["admin_token"]), **kwargs)
    rows, _ = audit_repo().query(action=action, limit=20)
    assert rows
    assert "supersecretvalue" not in str(rows[0])


def test_cli_round_trip(seeded_app, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(VALUE + "\n"))
    assert cli.main(["set"]) == 0
    capsys.readouterr()

    assert cli.main(["get"]) == 0
    captured = capsys.readouterr()
    assert captured.out == VALUE

    kai_e2b_key.clear()
    assert cli.main(["get"]) == 3
    assert capsys.readouterr().out == ""

    monkeypatch.setattr("sys.stdin", io.StringIO("bad"))
    assert cli.main(["set"]) == 2


def test_cli_get_fails_on_a_row_that_no_longer_decrypts(seeded_app, monkeypatch, capsys):
    kai_e2b_key.store(VALUE)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    capsys.readouterr()
    assert cli.main(["get"]) == 1
    assert capsys.readouterr().out == ""


DOMAIN_PATH = "/api/admin/kai/e2b-domain"


def test_domain_write_requires_admin(seeded_app, overlay_dir):
    r = seeded_app["client"].put(
        DOMAIN_PATH, headers=_auth(seeded_app["analyst_token"]), json={"domain": "e2b-juliett.dev"}
    )
    assert r.status_code == 403


def test_domain_round_trip_and_clear(seeded_app, overlay_dir):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    assert client.get(PATH, headers=admin).json()["domain"] == ""
    assert client.put(DOMAIN_PATH, headers=admin, json={"domain": " E2B-Juliett.dev "}).status_code == 204
    assert client.get(PATH, headers=admin).json() == {"has_value": False, "domain": "e2b-juliett.dev"}
    assert "e2b_domain: e2b-juliett.dev" in (overlay_dir / "instance.yaml").read_text()
    assert client.put(DOMAIN_PATH, headers=admin, json={"domain": ""}).status_code == 204
    assert client.get(PATH, headers=admin).json()["domain"] == ""


@pytest.mark.parametrize(
    "value", ["e2b.dev\nFOO=1", "a=b", "http://e2b.dev", "-bad.dev", "evil.example.com", "api.e2b.dev"]
)
def test_a_malformed_domain_is_refused_and_changes_nothing(seeded_app, overlay_dir, value):
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    client.put(DOMAIN_PATH, headers=admin, json={"domain": "e2b-juliett.dev"})
    r = client.put(DOMAIN_PATH, headers=admin, json={"domain": value})
    assert r.status_code == 422, r.text
    assert isinstance(r.json()["detail"], str)
    assert client.get(PATH, headers=admin).json()["domain"] == "e2b-juliett.dev"


def test_domain_write_is_audited_as_an_instance_config_update(seeded_app, overlay_dir):
    from src.repositories import audit_repo

    seeded_app["client"].put(DOMAIN_PATH, headers=_auth(seeded_app["admin_token"]), json={"domain": "e2b.dev"})
    rows, _ = audit_repo().query(action="instance_config.update", limit=20)
    assert rows
    assert "kai.e2b_domain" in str(rows[0])


def test_cli_domain(seeded_app, overlay_dir, capsys):
    capsys.readouterr()
    assert cli.main(["domain"]) == 3
    assert capsys.readouterr().out == ""

    seeded_app["client"].put(DOMAIN_PATH, headers=_auth(seeded_app["admin_token"]), json={"domain": "e2b-juliett.dev"})
    capsys.readouterr()
    assert cli.main(["domain"]) == 0
    assert capsys.readouterr().out == "e2b-juliett.dev"


def test_cli_domain_refuses_a_stored_domain_outside_the_allowlist(seeded_app, overlay_dir, capsys):
    from app.instance_config import reset_cache

    (overlay_dir / "instance.yaml").write_text("kai:\n  e2b_domain: evil.example.com\n")
    reset_cache()
    capsys.readouterr()
    assert cli.main(["domain"]) == 1
    assert capsys.readouterr().out == ""


def test_cli_domain_treats_a_non_string_value_as_malformed(seeded_app, overlay_dir, capsys):
    from app.instance_config import reset_cache

    (overlay_dir / "instance.yaml").write_text("kai:\n  e2b_domain: 42\n")
    reset_cache()
    capsys.readouterr()
    assert cli.main(["domain"]) == 1
    assert capsys.readouterr().out == ""


def test_cli_domain_fails_on_a_corrupt_overlay(seeded_app, overlay_dir, capsys):
    (overlay_dir / "instance.yaml").write_text("kai: [unclosed\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 1
    assert capsys.readouterr().out == ""


def test_cli_domain_is_unset_without_an_overlay_file(seeded_app, overlay_dir, capsys):
    assert not (overlay_dir / "instance.yaml").exists()
    capsys.readouterr()
    assert cli.main(["domain"]) == 3
    assert capsys.readouterr().out == ""


def test_cli_domain_reads_a_valid_overlay(seeded_app, overlay_dir, capsys):
    (overlay_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b.dev\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 0
    assert capsys.readouterr().out == "e2b.dev"


@pytest.fixture
def static_dir(tmp_path, monkeypatch):
    from config import loader

    directory = tmp_path / "static-config"
    directory.mkdir()
    monkeypatch.setattr(loader, "CONFIG_DIR", directory)
    return directory


def test_cli_domain_reads_a_static_only_domain(seeded_app, overlay_dir, static_dir, capsys):
    (static_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b-juliett.dev\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 0
    assert capsys.readouterr().out == "e2b-juliett.dev"


def test_cli_domain_overlay_overrides_static(seeded_app, overlay_dir, static_dir, capsys):
    (static_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b-juliett.dev\n")
    (overlay_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b.dev\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 0
    assert capsys.readouterr().out == "e2b.dev"


def test_cli_domain_fails_on_a_corrupt_static_config(seeded_app, overlay_dir, static_dir, capsys):
    (static_dir / "instance.yaml").write_text("kai: [unclosed\n")
    (overlay_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b.dev\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 1
    assert capsys.readouterr().out == ""


def test_cli_domain_overlay_kai_null_drops_the_static_domain(seeded_app, overlay_dir, static_dir, capsys):
    (static_dir / "instance.yaml").write_text("kai:\n  e2b_domain: e2b-juliett.dev\n")
    (overlay_dir / "instance.yaml").write_text("kai: null\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 3
    assert capsys.readouterr().out == ""


def test_cli_domain_resolves_env_refs_in_the_static_config(seeded_app, overlay_dir, static_dir, monkeypatch, capsys):
    monkeypatch.setenv("KAI_TEST_DOMAIN", "e2b-juliett.dev")
    (static_dir / "instance.yaml").write_text("kai:\n  e2b_domain: '${KAI_TEST_DOMAIN}'\n")
    capsys.readouterr()
    assert cli.main(["domain"]) == 0
    assert capsys.readouterr().out == "e2b-juliett.dev"


def test_cli_domain_treats_an_empty_static_config_as_unset(tmp_path, monkeypatch, capsys):
    from config import loader
    from scripts import kai_e2b_key as cli

    static_dir = tmp_path / "static-config"
    static_dir.mkdir()
    (static_dir / "instance.yaml").write_text("", encoding="utf-8")
    monkeypatch.setattr(loader, "CONFIG_DIR", static_dir)
    state = tmp_path / "data"
    (state / "state").mkdir(parents=True)
    monkeypatch.setenv("DATA_DIR", str(state))

    assert cli.main(["domain"]) == 3
    assert capsys.readouterr().out == ""
