"""`metrics_list` / `metric_get` — the metric REGISTRY on the agent surfaces.

Why these tools exist at all: `metric_definitions` had no MCP surface. REST
(`GET /api/metrics`) and the CLI (`agnes catalog --metrics`) could always read
a canonical definition, but nothing an agent could call could — and the chat
sandbox on the `kai-agent` provider ships no `agnes` binary (`app/api/kai.py`
renders the workspace prompt with `has_cli=False`), so it had no way to obey
the one rule that prompt states twice: never invent a metric calculation.

The neighbouring semantic tools are not substitutes, which is what the last
test here pins: `get_semantic_context` resolves against Ossie DOCUMENTS, so a
metric imported straight into the registry is invisible to it.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")


_SQL = "SELECT date_trunc('month', d) AS m, SUM(amount) FROM revenue GROUP BY 1"


@pytest.fixture
def metrics_env(e2e_env, monkeypatch, shared_app):
    """`call_tool` invoking a registered foundation tool directly, with the
    tool's internal `httpx.AsyncClient()` self-call routed back into the SAME
    in-process app (the `tests/test_data_apps_preview.py::preview_env` idiom)."""
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories import metric_repo
    from src.repositories.access_tokens import AccessTokenRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        UserRepository(conn).create(id="u1", email="u1@test.local", name="U1")
        tid = str(uuid.uuid4())
        pat = create_access_token("u1", "u1@test.local", token_id=tid, typ="pat")
        AccessTokenRepository(conn).create(
            id=tid,
            user_id="u1",
            name="u1-pat",
            token_hash=hashlib.sha256(pat.encode()).hexdigest(),
            prefix=tid.replace("-", "")[:8],
            expires_at=None,
        )
    finally:
        conn.close()

    # No `table_name`/`tables`: nothing to gate, so the metric is visible to
    # any authenticated caller (`_first_inaccessible_table` returns None).
    # RBAC filtering itself is already covered by tests/test_metrics.py.
    metric_repo().create(
        id="revenue/mrr",
        name="mrr",
        display_name="MRR",
        category="revenue",
        sql=_SQL,
        description="Monthly recurring revenue",
        grain="monthly",
        notes=["Excludes refunds"],
    )

    app = shared_app
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *a, **k: real_client(transport=httpx.ASGITransport(app=app), base_url="http://t"),
    )

    import app.api.mcp_http as mcp_mod

    def call_tool(name: str, **kwargs):
        token = mcp_mod._current_token.set(pat)
        try:
            return asyncio.run(getattr(mcp_mod, name)(**kwargs))
        finally:
            mcp_mod._current_token.reset(token)

    return call_tool


def test_metrics_list_returns_the_registered_metrics(metrics_env):
    out = metrics_env("metrics_list")

    assert out["count"] == 1
    ids = [m["id"] for m in out["metrics"]]
    assert ids == ["revenue/mrr"]


def test_metrics_list_filters_by_category(metrics_env):
    assert metrics_env("metrics_list", category="revenue")["count"] == 1
    assert metrics_env("metrics_list", category="headcount")["count"] == 0


def test_metrics_list_is_an_index_and_does_not_carry_sql(metrics_env):
    """Discovery must stay bounded. `GET /api/metrics` returns the FULL
    registry record — canonical `sql`, every `sql_variants` entry,
    `validation` — so forwarding it unchanged put multiple kilobytes per
    metric on a call whose whole job is "which metrics exist", and made the
    tool's own docstring false (caught in review on the PR that added it).
    `metric_get` is the one that carries SQL."""
    row = metrics_env("metrics_list")["metrics"][0]

    assert "sql" not in row
    assert "sql_variants" not in row
    assert "validation" not in row
    # ...while everything discovery actually needs survives.
    assert row["id"] == "revenue/mrr"
    assert row["category"] == "revenue"
    assert row["grain"] == "monthly"
    assert row["description_text"] == "Monthly recurring revenue"


def test_next_offset_is_null_when_everything_fits(metrics_env):
    out = metrics_env("metrics_list")

    assert out["metrics_next_offset"] is None
    assert out["count"] == 1


def test_every_metric_stays_reachable_when_a_page_is_trimmed(metrics_env, monkeypatch):
    """Compaction alone was a REACHABILITY hole, not just a disclosure one.

    `compact_listing` drops from the tail, and `category` was the only
    narrowing input — so a category whose page did not fit had metrics that
    no call could ever return. `metric_get` needs an id, and those ids were
    unobtainable (caught in review on the PR that added the compaction). Walking
    `metrics_next_offset` must therefore yield every metric exactly once.
    """
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "700")
    from src.repositories import metric_repo

    for i in range(12):
        metric_repo().create(
            id=f"revenue/m{i:02d}",
            name=f"m{i:02d}",
            display_name=f"M{i:02d}",
            category="revenue",
            sql="SELECT 1",
            description="a padded description " * 6,
        )

    seen: list[str] = []
    offset, pages = 0, 0
    while True:
        out = metrics_env("metrics_list", offset=offset)
        pages += 1
        assert pages < 50, "next_offset is not advancing"
        seen += [m["id"] for m in out["metrics"]]
        nxt = out["metrics_next_offset"]
        if nxt is None:
            break
        assert nxt > offset, f"offset must advance: {nxt} <= {offset}"
        offset = nxt

    assert pages > 1, "budget too generous — this test never exercised trimming"
    # 12 seeded + the fixture's own revenue/mrr, each returned exactly once.
    assert out["count"] == 13
    assert sorted(seen) == sorted(set(seen))
    assert len(seen) == 13


def test_a_budget_that_fits_no_row_yields_an_id_only_page(metrics_env, monkeypatch):
    """The anti-stall guard must not become an anti-budget one.

    When `compact_listing` withholds everything — the budget is smaller than
    its own envelope — restoring the projected row handed back exactly the
    oversized payload compaction exists to prevent, `description_text` and
    all (caught in review on the PR that added the guard). The page now carries
    the id alone: enough for `metric_get`, enough to advance the offset.
    """
    monkeypatch.setenv("AGNES_MCP_SEARCH_MAX_CHARS", "100")
    from src.repositories import metric_repo

    metric_repo().create(
        id="revenue/huge",
        name="huge",
        display_name="Huge",
        category="revenue",
        sql="SELECT 1",
        description="x" * 10_000,
    )

    out = metrics_env("metrics_list")

    assert out["metrics"], "a page that returns nothing at all would stall the walk"
    for row in out["metrics"]:
        assert set(row) == {"id"}, f"only the id may survive a zero-fit page, got {sorted(row)}"
    assert out["truncated"] is True
    # `compact_listing`'s own diagnosis stands, unembellished. A note of our
    # own would be the one avoidable part of an overrun this branch cannot
    # otherwise escape — the helper's floor is ~220 characters whatever the
    # budget says, so the id is all this tool adds on top.
    assert "smaller than the response envelope" in out["truncated_note"]
    from src.mcp_tooling import wire_size

    assert wire_size(out) < 300, f"the tool must add little beyond the helper's floor, got {wire_size(out)}"
    # ...and the walk still advances rather than repeating offset 0 forever.
    assert out["metrics_next_offset"] == 1


@pytest.mark.parametrize("bad_id", ["revenue/net#mrr", "revenue/net?mrr", "revenue/net%mrr"])
def test_metric_get_survives_uri_punctuation_in_an_id(metrics_env, bad_id):
    """`?` and `#` in a raw id start a query and a fragment, truncating the
    request path — and nothing in `MetricCreate.id` or the YAML importer
    rejects them, so a listed metric could be unreadable through this tool
    (caught in review on the PR that added it)."""
    from src.repositories import metric_repo

    metric_repo().create(
        id=bad_id,
        name="net",
        display_name="Net",
        category="revenue",
        sql="SELECT 1",
    )

    assert metrics_env("metric_get", metric_id=bad_id)["id"] == bad_id


def test_metric_get_returns_the_canonical_sql(metrics_env):
    """The whole point of the tool: the SQL to ADAPT. `knowledge_search`
    already surfaced a metric's name and description and never this."""
    out = metrics_env("metric_get", metric_id="revenue/mrr")

    assert out["sql"] == _SQL
    assert out["grain"] == "monthly"
    assert out["notes"] == ["Excludes refunds"]


def test_metric_get_accepts_the_id_with_a_leading_slash(metrics_env):
    """A model that reads `<category>/<name>` off a listing sometimes writes
    it with a leading separator; the id is a path parameter, so an unstripped
    one would produce a double slash and a 404."""
    assert metrics_env("metric_get", metric_id="/revenue/mrr")["id"] == "revenue/mrr"


def test_metric_get_raises_for_an_unknown_id(metrics_env):
    with pytest.raises(Exception) as exc:
        metrics_env("metric_get", metric_id="revenue/nope")
    assert "404" in str(exc.value) or "not found" in str(exc.value).lower()


def test_a_registry_metric_is_invisible_to_get_semantic_context(metrics_env):
    """The reason these tools had to exist rather than the caller being sent
    to the semantic layer: a metric imported or authored straight into
    `metric_definitions` belongs to no Ossie document, so the document-shaped
    lookup cannot see it. If this ever starts failing, the two surfaces have
    converged and this pair's rationale needs rereading — not the assertion
    flipping."""
    out = metrics_env("get_semantic_context", semantic_type="metric")

    found = [obj.get("name") for result in out.get("results", []) for obj in result.get("objects", [])]
    assert "mrr" not in found
