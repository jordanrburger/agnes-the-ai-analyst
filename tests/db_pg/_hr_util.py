from __future__ import annotations

import pytest
import sqlalchemy as sa
import yaml
from cryptography.fernet import Fernet

from scripts.dev.directory_mocks.state import Mock
from scripts.dev.directory_mocks.transport import mock_client

from ._parity_sweep_util import build_seeded_client

WORKDAY_HOST = "https://wd5.workday.example"
PERSONIO_HOST = "https://api.personio.example"

WORKDAY_SOURCE = {
    "kind": "hris:workday",
    "base_url": WORKDAY_HOST,
    "tenant": "lumen",
    "username": "isu_agnes@lumen",
}
PERSONIO_SOURCE = {
    "kind": "hris:personio",
    "base_url": PERSONIO_HOST,
    "client_id": "client-lumen",
    "company_id": "7001",
}


def write_settings(tmp_path, *, grace: int = 30, sources: dict | None = None, public_url: str | None = None) -> None:
    from app import instance_config

    directory: dict = {"sync": {"enabled": True, "departure_grace_days": grace}}
    if sources:
        directory["sources"] = sources
    config: dict = {"features": {"people": True}, "directory": directory}
    if public_url:
        config["server"] = {"public_url": public_url}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump(config))
    instance_config._instance_config = None


class HrWorld:
    def __init__(self, client, token, mock, engine, tmp_path, sleeps, sources):
        self.client, self.token, self.mock, self.engine = client, token, mock, engine
        self.tmp_path, self.sleeps, self.sources = tmp_path, sleeps, sources
        self.public_url = None

    def configure(self, *, grace: int = 30) -> None:
        write_settings(self.tmp_path, grace=grace, sources=self.sources, public_url=self.public_url)

    def sweep(self, name: str, **kwargs) -> dict:
        from app.auth.directory_sync import hr_sweep

        return hr_sweep.sweep_source(name, **kwargs)

    def scalar(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).scalar()

    def rows(self, query: str, **params):
        with self.engine.connect() as conn:
            return conn.execute(sa.text(query), params).mappings().all()

    def person(self, key: str):
        return self.mock.world.people[key]

    def member(self, unit: str, index: int = 0):
        return [p for p in self.mock.world.members(unit) if not p.title.endswith("Lead")][index]

    def visible(self, email: str):
        rows = self.rows("SELECT * FROM user_org_attributes WHERE email = :e", e=email)
        return rows[0] if rows else None

    def status_of(self, email: str) -> str:
        return self.rows("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=email)[0]["status"]

    def row_of(self, source: str, email: str):
        rows = self.rows(
            "SELECT * FROM directory_source_rows WHERE source = :s AND lower(email) = :e", s=source, e=email
        )
        return rows[0] if rows else None


def hr_world_fixture(
    tmp_path, monkeypatch, pg_engine, sources: dict, secrets: dict[str, str], public_url: str | None = None
):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    from app.auth.directory_sync import hr_sweep
    from src.directory.sources import hr, personio
    from src.repositories import system_secrets_repo

    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    write_settings(tmp_path, sources=sources, public_url=public_url)
    mock = Mock(control_secret="x")
    http = mock_client(mock)
    for name, value in secrets.items():
        system_secrets_repo().upsert(name, value)
    hr.set_http_factory(lambda: http)
    personio.clear_unit_cache()
    sleeps: list[float] = []
    monkeypatch.setattr(hr_sweep, "SLEEP", sleeps.append)
    return HrWorld(client, token, mock, pg_engine, tmp_path, sleeps, sources), hr


@pytest.fixture
def hr_reset():
    yield
    from src.directory.sources import hr, personio

    hr.set_http_factory(None)
    personio.clear_unit_cache()
