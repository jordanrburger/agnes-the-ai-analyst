"""``GET /api/artifacts/{id}/diff/{a}..{b}`` — who sees query SQL (review #17).

``GET .../data`` gives a query's SQL to Editors only; the version diff used to
put the raw ``queries.json`` text diff — every query's SQL, literals and
filters — in front of anyone with read access. A Reader now gets which queries
were added / removed / changed; an Editor also gets the SQL diff.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.artifacts import access
from app.auth.dependencies import get_current_user
from src.artifacts.diff import VersionText, compute_diff

_SQL_OLD = "SELECT secret_margin FROM finance WHERE region = 'EMEA'"
_SQL_NEW = "SELECT secret_margin FROM finance WHERE region = 'APAC'"


def _queries(sql: str) -> str:
    return json.dumps({"schema": 1, "queries": [{"name": "margin", "sql": sql, "max_rows": 10}]})


class _Svc:
    def __init__(self) -> None:
        self.limits = {"diff_max_bytes": 2 * 1024 * 1024}

    def _version_text(self, artifact_id: str, number: int) -> VersionText:
        return VersionText(
            number=number, html="", markdown=f"v{number}", queries=_queries(_SQL_OLD if number == 1 else _SQL_NEW)
        )

    def diff(self, artifact_id: str, a: int, b: int, fmt: str):
        # What ArtifactsService.diff does: the Reader-safe default.
        return compute_diff(self._version_text(artifact_id, a), self._version_text(artifact_id, b), fmt, 10**7)


@pytest.fixture
def client_at(monkeypatch):
    from app.api import artifacts

    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    pub = {"id": "p1", "owner_user_id": "owner", "visibility": "instance", "instance_audience": "shared"}
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: type("R", (), {"get": lambda self, _id: pub})())
    app = FastAPI()
    app.include_router(artifacts.router)
    app.dependency_overrides[artifacts._service] = lambda: _Svc()
    app.dependency_overrides[get_current_user] = lambda: {"id": "someone"}

    def at(level: str) -> TestClient:
        monkeypatch.setattr(access, "effective_level", lambda user, row: level)
        return TestClient(app)

    return at


def test_reader_sees_query_names_not_sql(client_at):
    r = client_at("read").get("/api/artifacts/p1/diff/1..2", params={"fmt": "json"})
    assert r.status_code == 200, r.text
    section = r.json()["queries_diff"]
    assert section["queries"] == {"added": [], "removed": [], "changed": ["margin"]}
    assert "unified" not in section
    assert "secret_margin" not in r.text


@pytest.mark.parametrize("level", ["manage", "owner", "admin"])
def test_editor_sees_the_sql_diff(client_at, level):
    r = client_at(level).get("/api/artifacts/p1/diff/1..2", params={"fmt": "json"})
    assert r.status_code == 200, r.text
    unified = r.json()["queries_diff"]["unified"]
    assert "EMEA" in unified and "APAC" in unified
