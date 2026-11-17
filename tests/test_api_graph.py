"""REST-layer tests for the fact graph over Collections read surface
(build order steps 2+3 of
docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md).

DuckDB backend (the default ``seeded_app`` fixture) — proves the HTTP
wiring: the router-level feature-flag gate, request validation caps, auth,
and the PG-only typed-501 fail-clean shape. RBAC/projection depth against a
REAL Postgres backend lives in ``tests/db_pg/test_graph_read_pg.py`` (the
repository directly) and ``tests/db_pg/test_endpoints_behavioral.py``'s
``TestFactsReadSurfaceSmoke`` (round-trip through HTTP on Postgres).
"""

from __future__ import annotations

import pytest


@pytest.fixture
def graph_client(seeded_app, duckdb_backend_pinned, monkeypatch):
    # `duckdb_backend_pinned`: the `*_fails_clean_on_duckdb` tests below must
    # resolve DuckDB regardless of a `tests/db_pg/` test having run earlier
    # in this worker process (issue #1658) — see `tests/_backend_pin.py`.
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    return seeded_app


def _headers(app):
    return {"Authorization": f"Bearer {app['admin_token']}"}


_ROUTES = {
    "search": ("POST", "/api/graph/search", {}),
    "neighbors": ("POST", "/api/graph/neighbors", {"subject_id": "f_x"}),
    "claims": ("GET", "/api/graph/f_x/claims", None),
    "type_map": ("GET", "/api/graph/type-map", None),
    "facets": ("GET", "/api/graph/facets", None),
    "edges": ("POST", "/api/graph/edges", {"edge_type": "owned_by"}),
    "aggregate": ("POST", "/api/graph/aggregate", {"metric": "count", "type": "person"}),
}


def _call(app, method, path, body, headers=None):
    return app["client"].request(method, path, json=body, headers=headers)


@pytest.mark.parametrize("route", ["search", "neighbors", "claims", "type_map", "facets", "edges", "aggregate"])
def test_graph_route_404s_when_flag_off(seeded_app, route, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    r = _call(seeded_app, *_ROUTES[route], headers=_headers(seeded_app))
    assert r.status_code == 404


@pytest.mark.parametrize("route", ["search", "type_map", "facets", "edges", "aggregate"])
def test_graph_route_requires_authentication(graph_client, route):
    r = _call(graph_client, *_ROUTES[route])
    assert r.status_code == 401


@pytest.mark.parametrize("route", ["search", "claims", "neighbors", "type_map", "facets", "edges"])
def test_graph_route_fails_clean_on_duckdb(graph_client, route):
    r = _call(graph_client, *_ROUTES[route], headers=_headers(graph_client))
    assert r.status_code == 501, r.text
    body = r.json()
    assert body["error"] == "requires_postgres_backend"
    assert body["feature"] == "graph"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        pytest.param("POST", "/api/graph/search", {"limit": 101}, id="search_limit_over_100"),
        pytest.param("POST", "/api/graph/search", {"limit": 0}, id="search_limit_zero"),
        pytest.param("POST", "/api/graph/neighbors", {}, id="neighbors_requires_subject_id"),
        pytest.param("POST", "/api/graph/neighbors", {"subject_id": "f_x", "depth": 3}, id="neighbors_depth_over_2"),
        pytest.param(
            "POST", "/api/graph/neighbors", {"subject_id": "f_x", "fanout": 101}, id="neighbors_fanout_over_100"
        ),
        pytest.param(
            "POST", "/api/graph/neighbors", {"subject_id": "f_x", "limit": 501}, id="neighbors_limit_over_500"
        ),
        pytest.param("POST", "/api/graph/search", {"type": "person", "bogus": "nope"}, id="search_unknown_field"),
        pytest.param(
            "POST", "/api/graph/neighbors", {"subject_id": "f_x", "bogus": "nope"}, id="neighbors_unknown_field"
        ),
        pytest.param(
            "GET",
            "/api/graph/facets?types=" + ",".join(f"t{i}" for i in range(13)),
            None,
            id="facets_rejects_an_absurd_type_list",
        ),
        pytest.param("POST", "/api/graph/edges", {}, id="edges_requires_edge_type"),
        pytest.param("POST", "/api/graph/edges", {"edge_type": "owned_by", "limit": 101}, id="edges_limit_over_100"),
        pytest.param(
            "POST", "/api/graph/edges", {"edge_type": "owned_by", "include_claims": 4}, id="edges_include_claims_over_3"
        ),
        pytest.param(
            "POST",
            "/api/graph/edges",
            {"edge_type": "owned_by", "extend_edge_type": "in_industry", "extend_from": "middle"},
            id="edges_extend_from_must_name_an_endpoint",
        ),
        pytest.param("POST", "/api/graph/edges", {"edge_type": "owned_by", "bogus": 1}, id="edges_unknown_field"),
        pytest.param(
            "POST",
            "/api/graph/neighbors",
            {"subject_id": "f_x", "include_claims": 4},
            id="neighbors_include_claims_over_3",
        ),
        pytest.param("POST", "/api/graph/search", {"include_claims": 4}, id="search_include_claims_over_3"),
        pytest.param("GET", "/api/graph/f_x/claims?limit=201", None, id="claims_limit_over_200"),
        pytest.param("GET", "/api/graph/f_x/claims?limit=0", None, id="claims_limit_zero"),
    ],
)
def test_graph_request_validation_is_422(graph_client, method, path, body):
    r = _call(graph_client, method, path, body, headers=_headers(graph_client))
    assert r.status_code == 422, r.text


def test_search_accepts_q_field(graph_client):
    """`q` is a real, modeled field — not swallowed, not a 422 — it just
    can't get past the PG-only gate on this DuckDB-backed fixture."""
    r = graph_client["client"].post(
        "/api/graph/search", json={"type": "person", "q": "Alice"}, headers=_headers(graph_client)
    )
    assert r.status_code == 501, r.text


def test_search_statement_timeout_is_a_typed_hinted_error(seeded_app, monkeypatch):
    """A `GraphQueryTimeout` from the repository (the statement outlived
    its Postgres statement timeout) is translated to a typed `504` whose
    `detail` carries a stable `reason` and the repository's own forward-
    pointing `hint` — never an unhandled `500` with the driver message. The
    CLI's `render_error` already pretty-prints `{"reason", "hint"}` dicts,
    so the same body reads well on every surface."""
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    import app.api.graph as facts_mod
    from src.repositories.graph_pg import GraphQueryTimeout

    class _FakeRepo:
        def search(self, user, **kwargs):
            raise GraphQueryTimeout("The fact search did not finish in time. Narrow `q` to a longer name.")

    monkeypatch.setattr(facts_mod, "graph_repo", lambda: _FakeRepo())

    r = seeded_app["client"].post(
        "/api/graph/search", json={"type": "person", "q": "llr"}, headers=_headers(seeded_app)
    )
    assert r.status_code == 504, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "facts_search_timeout"
    assert "Narrow `q`" in detail["hint"]
