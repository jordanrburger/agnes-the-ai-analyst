from __future__ import annotations

from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _auth, passthrough  # noqa: F401


class _ConnectionsDown:
    def __getattr__(self, name):
        def _down(*_a, **_k):
            raise RuntimeError("connections unreadable")

        return _down


def test_a_query_while_the_mode_is_unresolvable_answers_503_and_runs_nothing(passthrough, monkeypatch):  # noqa: F811
    set_bigquery_connection_mode("service")
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _ConnectionsDown())

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["reason"] == "enforcement_unresolvable"
    assert r.headers.get("retry-after") == "5"
    assert passthrough.analytics.fetched == []


def test_an_unresolvable_mode_is_not_a_passthrough_mode_for_the_documentation_gate(monkeypatch):
    from app.documentation import _gate_bigquery_passthrough

    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: _ConnectionsDown())

    assert _gate_bigquery_passthrough() is False
