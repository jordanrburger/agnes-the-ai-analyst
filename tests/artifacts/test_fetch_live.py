# ruff: noqa: F811
from __future__ import annotations

import asyncio
import copy
import inspect
import json
import threading
import time
from datetime import date

import pytest

from app.api.mcp_policy import CallerAuthority
from app.coordination.base import CoordinationUnavailable
from app.services.passthrough_call import (
    FORBIDDEN,
    NEEDS_CONNECTION,
    OK,
    THROTTLED,
    UNAVAILABLE,
    UPSTREAM_ERROR,
    PassthroughContext,
    PassthroughOutcome,
)
from src.artifacts.errors import ArtifactError
from src.artifacts.fetch_live import binding as real_binding
from src.artifacts.live_data import VIEWER_RUN_LEASE_PREFIX
from src.artifacts.mcp_fetch_admission import admit_all as real_admit_all
from src.source_access import session_origin
from tests._wait import wait_until
from tests.artifacts.test_filtered_runs import direct_switch  # noqa: F401
from tests.artifacts.test_live_data import (  # noqa: F401
    VIEWER,
    _artifact,
    access,
    audience,
    limits,
    live,
    repos,
    runner,
    store,
    svc,
)

OTHER = {"id": "u1", "email": "a@example.com", "groups": ["Sales"]}

BUNDLE = {
    "schema": 1,
    "fetches": [
        {
            "name": "issues",
            "source": "github",
            "tool": "search_issues",
            "arguments": {"q": "is:open", "since": {"$relative_date": {"days_ago": 7}}},
            "rows_path": "items",
            "columns": [{"name": "id", "path": "id", "type": "BIGINT"}],
            "incomplete_path": "incomplete_results",
        }
    ],
    "queries": [
        {"name": "open_issues", "sql": "SELECT count(*) AS n, sum(id) AS total FROM issues", "over": "fetches"},
        {"name": "revenue", "sql": "SELECT 1 AS n FROM orders"},
    ],
}


@pytest.fixture
def cache():
    from app.coordination.memory import MemoryCoordinationBackend

    return MemoryCoordinationBackend()


UNLIMITED_SQL_CHILD = """import importlib.util, os, sys
spec = importlib.util.spec_from_file_location("fetch_sql_child", sys.argv.pop(1))
child = importlib.util.module_from_spec(spec)
spec.loader.exec_module(child)
child.apply_limits = lambda *_limits: None
child.address_space_in_use = lambda: 0
code = child.main(sys.argv)
sys.stdout.flush()
os._exit(code)
"""


@pytest.fixture(autouse=True)
def sql_child_without_os_limits(tmp_path_factory, monkeypatch):
    from src.artifacts import fetch_sql

    if fetch_sql.isolation_available():
        return
    script = tmp_path_factory.mktemp("sql-child") / "unlimited_child.py"
    script.write_text(UNLIMITED_SQL_CHILD, encoding="utf-8")
    real_start = fetch_sql.start_child

    def start(argv, workdir):
        index = argv.index(str(fetch_sql._CHILD_SCRIPT))
        return real_start([*argv[:index], str(script), *argv[index:]], workdir)

    monkeypatch.setattr(fetch_sql, "isolation_available", lambda: True)
    monkeypatch.setattr(fetch_sql, "start_child", start)


class Upstream:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.answer: PassthroughOutcome = self.ok()
        self.answers: dict[str, PassthroughOutcome] = {}
        self.hold: threading.Event | None = None
        self.entered = threading.Event()
        self.on_call = None
        self.budget_ok = True
        self.check: PassthroughOutcome = PassthroughOutcome(OK, "admitted", source_id="src-gh")
        self.refused: dict[str, tuple[str, str]] = {}
        self.switch = True
        self.binding = "b1"

    @staticmethod
    def ok(incomplete: bool = False) -> PassthroughOutcome:
        data = {"items": [{"id": 900001, "title": "zebra"}, {"id": 900002}], "incomplete_results": incomplete}
        text = json.dumps(data)
        return PassthroughOutcome(OK, "ok", source_id="src-gh", text=text, data=data, response_bytes=len(text))

    async def call(self, tool_id, arguments, ctx, *, before_dispatch=None):
        if before_dispatch is not None:
            held = before_dispatch()
            if inspect.isawaitable(held):
                held = await held
            if held is not None:
                return held
        self.calls.append({"tool_id": tool_id, "arguments": dict(arguments), "user": ctx.authority.user_id})
        self.entered.set()
        if self.on_call is not None:
            self.on_call()
        if self.hold is not None:
            await asyncio.to_thread(self.hold.wait, 10)
        return self.answers.get(tool_id, self.answer)


@pytest.fixture
def upstream(monkeypatch):
    from src.artifacts import fetch_live, mcp_fetch, mcp_fetch_admission

    state = Upstream()

    def admit_all(fetches, **_kw):
        out = []
        for fetch in fetches:
            code, message = state.refused.get(fetch.name, (None, None))
            out.append(mcp_fetch_admission.Admission(fetch.name, code, message, tool={"tool_id": "t-search"}))
        return out

    monkeypatch.setattr(mcp_fetch_admission, "enabled", lambda: state.switch)
    monkeypatch.setattr(mcp_fetch_admission, "admit_all", admit_all)
    monkeypatch.setattr("app.services.passthrough_call.check_passthrough", lambda *_a, **_k: state.check)
    monkeypatch.setattr(fetch_live, "binding", lambda _manifest, user_id: f"{state.binding}:{user_id}")
    monkeypatch.setattr(mcp_fetch, "_default_call", state.call)
    monkeypatch.setattr(mcp_fetch, "resolve_tool_id", lambda _source, _tool: "t-search")
    monkeypatch.setattr(mcp_fetch, "reserve_fetch_call", lambda *_a, **_k: state.budget_ok)
    monkeypatch.setattr(
        mcp_fetch,
        "_default_context",
        lambda principal, attribution: PassthroughContext(
            authority=CallerAuthority(user_id=principal["id"]), reader_credential_only=True, attribution=attribution
        ),
    )
    return state


@pytest.fixture
def pub(svc, repos, upstream):
    return _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BUNDLE))


TWO_FETCHES = copy.deepcopy(BUNDLE)
TWO_FETCHES["fetches"].append({**copy.deepcopy(BUNDLE["fetches"][0]), "name": "prs", "tool": "search_prs"})


@pytest.fixture
def registry(repos, upstream, monkeypatch):
    from types import SimpleNamespace

    from cryptography.fernet import Fernet

    from src.artifacts import fetch_live, mcp_fetch, mcp_fetch_admission
    from src.repositories.mcp_sources_pg import MCPSourcePgRepository
    from src.repositories.mcp_user_oauth_tokens_pg import MCPUserOAuthTokenPgRepository
    from src.repositories.tool_registry_pg import ToolRegistryPgRepository

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    engine = repos["data"].engine
    sources = MCPSourcePgRepository(engine)
    tools = ToolRegistryPgRepository(engine)
    tokens = MCPUserOAuthTokenPgRepository(engine)
    sources.upsert(
        id="src-gh",
        name="github",
        transport="http",
        url="https://mcp.example.com/mcp",
        auth_method="oauth",
        scope="per_user",
    )

    def tool(name: str, enabled: bool = True) -> None:
        tools.upsert(
            tool_id=f"t-{name}",
            source_id="src-gh",
            original_name=name,
            exposed_name=f"github_{name}",
            mode="passthrough",
            input_schema={"type": "object"},
            enabled=enabled,
        )

    tool("search_issues")
    tool("search_prs")
    for user in ("u1", "u2"):
        tokens.upsert("src-gh", user, f"access-{user}", refresh_token=f"refresh-{user}")
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: sources, raising=False)
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: tools, raising=False)
    monkeypatch.setattr("src.repositories.mcp_user_oauth_tokens_repo", lambda: tokens, raising=False)
    monkeypatch.setattr(fetch_live, "binding", real_binding)
    monkeypatch.setattr(mcp_fetch_admission, "admit_all", real_admit_all)
    monkeypatch.setattr(
        mcp_fetch_admission, "allowed_tools", lambda: frozenset({"github/search_issues", "github/search_prs"})
    )
    monkeypatch.setattr(mcp_fetch, "resolve_tool_id", lambda _source, name: f"t-{name}")
    return SimpleNamespace(sources=sources, tools=tools, tokens=tokens, tool=tool)


@pytest.fixture
def real_pub(svc, repos, registry):
    return _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BUNDLE))


@pytest.fixture
def two_pub(svc, repos, registry):
    return _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(TWO_FETCHES))


def _payload(live, pub, cache, viewer=VIEWER):
    from src.artifacts import fetch_live

    manifest = live.manifest(pub)
    part = fetch_live.current_key_part(live, pub, manifest, viewer)
    raw = cache.kv_get(fetch_live.cache_key(pub, manifest, viewer, part))
    return None if raw is None else json.loads(raw)


def _refresh(live, pub, viewer=VIEWER):
    return live.refresh_viewer(pub, viewer=viewer)["results"]


def _due_now(live, monkeypatch):
    monkeypatch.setattr(live, "next_allowed_at", lambda *_a, **_k: None)


def test_a_refresh_fetches_as_the_reader_runs_the_sql_and_serves_completeness(live, pub, upstream, runner, cache):
    results = _refresh(live, pub)

    fetched = results["open_issues"]
    assert fetched["rows"] == [[2, 1800003]] and fetched["error"] is None
    assert [c["user"] for c in upstream.calls] == ["u2"]
    assert upstream.calls[0]["arguments"]["q"] == "is:open"
    assert results["revenue"]["rows"] == [[1]] and len(runner.calls) == 1
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["rows"] == [[2, 1800003]]
    assert snapshot["complete"] is True and "refusal" not in snapshot
    assert snapshot["completeness"]["fetches"]["issues"] == {"complete": True, "pages": 1, "rows": 2, "reason": None}
    manifest = live.manifest_for(pub, viewer=VIEWER)
    entry = next(q for q in manifest["queries"] if q["name"] == "open_issues")
    assert entry["over"] == "fetches" and entry["complete"] is True and entry["row_count"] == 1


def test_the_cache_keeps_query_outputs_and_completeness_never_fetched_rows(live, pub, upstream, cache):
    _refresh(live, pub)

    payload = _payload(live, pub, cache)
    assert payload is not None
    raw = json.dumps(payload) + (cache.kv_get(live._viewer_cache_key(pub, VIEWER)) or "")
    assert "900001" not in raw and "900002" not in raw and "zebra" not in raw
    stored = payload["results"]["open_issues"]
    assert stored["rows"] == [[2, 1800003]] and stored["completeness"]["complete"] is True


def test_an_upstream_incomplete_answer_marks_every_fetch_query_incomplete(live, pub, upstream):
    upstream.answer = Upstream.ok(incomplete=True)
    _refresh(live, pub)

    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["rows"] == [[2, 1800003]]
    assert snapshot["complete"] is False
    assert snapshot["completeness"]["reason"] == "upstream_incomplete"


def test_two_readers_never_share_a_cached_fetch(live, pub, upstream):
    _refresh(live, pub)

    assert live.snapshot(pub, "open_issues", viewer=OTHER) is None
    _refresh(live, pub, viewer=OTHER)
    assert [c["user"] for c in upstream.calls] == ["u2", "u1"]
    assert live._viewer_cache_key(pub, VIEWER) != live._viewer_cache_key(pub, OTHER)


def test_a_reconnect_is_a_cache_miss(live, pub, upstream):
    _refresh(live, pub)
    assert live.snapshot(pub, "open_issues", viewer=VIEWER)["rows"] == [[2, 1800003]]

    upstream.binding = "b2"
    assert live.snapshot(pub, "open_issues", viewer=VIEWER) is None


@pytest.mark.parametrize("revoke", ["grant", "credential", "tool_disabled", "allowlist", "switch"])
def test_an_agnes_side_revocation_drops_cached_rows_on_the_next_serve(live, pub, upstream, revoke):
    _refresh(live, pub)
    if revoke == "grant":
        upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant for this tool", source_id="src-gh")
    elif revoke == "credential":
        upstream.check = PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect", source_id="src-gh")
    elif revoke == "tool_disabled":
        upstream.refused["issues"] = ("fetch_tool_unavailable", "github/search_issues is not an enabled tool")
    elif revoke == "allowlist":
        upstream.refused["issues"] = ("fetch_tool_not_allowed", "not on the list")
    else:
        upstream.switch = False

    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["row_count"] == 0
    assert snapshot["last_error"]
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]


def test_needs_connection_names_the_source_to_connect(live, pub, upstream):
    upstream.check = PassthroughOutcome(NEEDS_CONNECTION, "credential_missing", "connect github", source_id="src-gh")
    results = _refresh(live, pub)

    assert results["open_issues"]["error_connection"] == "github"
    assert results["open_issues"]["rows"] == []
    assert upstream.calls == []
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["error_connection"] == "github"
    assert snapshot["refusal"]["kind"] == "needs_connection"
    assert snapshot["refusal"]["connect_url"].endswith("/settings/connections?source=src-gh")


def test_forbidden_never_offers_to_connect(live, pub, upstream):
    upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
    results = _refresh(live, pub)

    assert "error_connection" not in results["open_issues"]
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert "error_connection" not in snapshot
    assert snapshot["refusal"] == {"kind": "forbidden", "source": "github"}


def test_a_transient_failure_carries_the_last_rows_forward_with_their_original_time(live, pub, upstream, monkeypatch):
    first = _refresh(live, pub)["open_issues"]
    _due_now(live, monkeypatch)
    upstream.answer = PassthroughOutcome(UPSTREAM_ERROR, "upstream_failed", "upstream is down", source_id="src-gh")

    again = _refresh(live, pub)["open_issues"]
    assert again["rows"] == [[2, 1800003]]
    assert again["refreshed_at"] == first["refreshed_at"]
    assert again["stale"] is True and "upstream is down" in again["error"]
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["stale"] is True and snapshot["refreshed_at"] == first["refreshed_at"]
    assert snapshot["run_date"] == first["run_date"]


def _items(*ids: int) -> PassthroughOutcome:
    data = {"items": [{"id": i} for i in ids], "incomplete_results": False}
    text = json.dumps(data)
    return PassthroughOutcome(OK, "ok", source_id="src-gh", text=text, data=data, response_bytes=len(text))


def test_a_query_over_fetches_that_outgrows_its_cap_fails_and_drops_its_last_rows(
    live, svc, repos, upstream, monkeypatch
):
    bundle = copy.deepcopy(BUNDLE)
    bundle["queries"][0] = {
        "name": "open_issues",
        "sql": "SELECT id FROM issues ORDER BY id",
        "over": "fetches",
        "max_rows": 1,
    }
    pub = _artifact(svc, repos, mode="viewer", queries=bundle)
    upstream.answer = _items(900001)
    assert _refresh(live, pub)["open_issues"]["rows"] == [[900001]]
    _due_now(live, monkeypatch)
    upstream.answer = _items(900001, 900002)

    again = _refresh(live, pub)["open_issues"]

    assert again["rows"] == [] and again["error_code"] == "row_cap_exceeded"
    assert "more than 1 rows" in again["error"]
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["rows"] == [] and snapshot["error_code"] == "row_cap_exceeded"
    assert live.snapshot(pub, "revenue", viewer=VIEWER)["rows"] == [[1]]


def _throttled_once(upstream, monkeypatch, retry_after):
    from src.artifacts import mcp_fetch

    monkeypatch.setattr(mcp_fetch, "MIN_RETRY_WAIT_S", 0.01)
    ok = upstream.answer
    upstream.answer = PassthroughOutcome(
        THROTTLED, "upstream_rate_limited", "slow down", retry_after=retry_after, source_id="src-gh"
    )
    upstream.on_call = lambda: setattr(upstream, "answer", ok) if len(upstream.calls) == 2 else None


def test_a_throttled_fetch_is_repeated_after_a_wait_that_ends_before_the_deadline(live, pub, upstream, monkeypatch):
    _throttled_once(upstream, monkeypatch, 0.01)
    fetched = _refresh(live, pub)["open_issues"]
    assert fetched["completeness"]["fetches"]["issues"] == {"complete": True, "pages": 1, "rows": 2, "reason": None}
    assert len(upstream.calls) == 2


@pytest.mark.parametrize("retry_after", [None, 3600.0])
def test_a_throttled_fetch_fails_the_refresh_at_once_when_no_wait_fits(live, pub, upstream, monkeypatch, retry_after):
    _throttled_once(upstream, monkeypatch, retry_after)
    assert _refresh(live, pub)["open_issues"]["error"]
    assert len(upstream.calls) == 1


def test_an_exhausted_budget_is_transient_and_says_so(live, pub, upstream, monkeypatch):
    _refresh(live, pub)
    _due_now(live, monkeypatch)
    upstream.budget_ok = False

    again = _refresh(live, pub)["open_issues"]
    assert again["rows"] == [[2, 1800003]] and again["stale"] is True
    snapshot = live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert snapshot["refusal"]["kind"] == "budget_exhausted"
    assert snapshot["rows"] == [[2, 1800003]]


@pytest.mark.parametrize(("kind", "connection"), [(NEEDS_CONNECTION, "github"), (UNAVAILABLE, None)])
def test_an_authorization_failure_on_refresh_drops_the_last_rows(live, pub, upstream, monkeypatch, kind, connection):
    _refresh(live, pub)
    _due_now(live, monkeypatch)
    upstream.answer = PassthroughOutcome(kind, "upstream_auth_rejected", "sign in again")

    again = _refresh(live, pub)["open_issues"]
    assert again["rows"] == [] and again.get("error_connection") == connection


def test_a_run_before_midnight_is_kept_under_its_own_day(live, pub, upstream, monkeypatch):
    from src.artifacts import fetch_live

    monkeypatch.setattr(fetch_live, "today", lambda: date(2026, 11, 10))
    results = _refresh(live, pub)
    assert results["open_issues"]["run_date"] == "2026-11-10"
    assert upstream.calls[0]["arguments"]["since"] == "2026-11-03"

    monkeypatch.setattr(fetch_live, "today", lambda: date(2026, 11, 11))
    assert live.snapshot(pub, "open_issues", viewer=VIEWER) is None

    monkeypatch.setattr(fetch_live, "today", lambda: date(2026, 11, 10))
    assert live.snapshot(pub, "open_issues", viewer=VIEWER)["run_date"] == "2026-11-10"


def test_two_concurrent_refreshes_share_one_fetch(live, pub, upstream, cache, monkeypatch):
    upstream.hold = threading.Event()
    waiting = threading.Event()
    owner = cache.lease_owner

    def watched(name):
        if threading.current_thread().name == "second":
            waiting.set()
        return owner(name)

    monkeypatch.setattr(cache, "lease_owner", watched)
    out: dict[str, dict] = {}

    def refresh(tag: str) -> None:
        out[tag] = _refresh(live, pub)["open_issues"]

    first = threading.Thread(target=refresh, args=("a",), name="first")
    second = threading.Thread(target=refresh, args=("b",), name="second")
    first.start()
    assert upstream.entered.wait(10)
    second.start()
    assert waiting.wait(10)
    upstream.hold.set()
    first.join(30)
    second.join(30)

    assert len(upstream.calls) == 1
    assert out["a"]["rows"] == out["b"]["rows"] == [[2, 1800003]]


def test_a_refresh_after_a_reconnect_runs_its_own_fetch_instead_of_joining(live, pub, upstream):
    upstream.hold = threading.Event()
    out: dict[str, dict] = {}
    first_running: list[bool] = []
    upstream.on_call = lambda: first_running.append("old" not in out)

    def refresh(tag: str) -> None:
        out[tag] = _refresh(live, pub)["open_issues"]

    first = threading.Thread(target=refresh, args=("old",), daemon=True)
    second = threading.Thread(target=refresh, args=("new",), daemon=True)
    try:
        first.start()
        assert upstream.entered.wait(10)
        upstream.binding = "b2"
        second.start()
        wait_until(lambda: len(first_running) == 2, timeout=30)
    finally:
        upstream.hold.set()
        first.join(30)
        if second.ident is not None:
            second.join(30)
    assert not first.is_alive() and not second.is_alive()
    assert first_running == [True, True]
    assert out["new"]["rows"] == [[2, 1800003]]
    assert live.snapshot(pub, "open_issues", viewer=VIEWER)["rows"] == [[2, 1800003]]


def test_nothing_is_kept_after_the_deadline(live, pub, upstream, cache, monkeypatch):
    from src.artifacts import fetch_live

    now = {"t": time.monotonic()}
    monkeypatch.setattr(fetch_live, "_clock", lambda: now["t"])

    def overrun() -> None:
        now["t"] += 10_000

    upstream.on_call = overrun
    results = _refresh(live, pub)
    assert results["open_issues"]["rows"] == [] and results["open_issues"]["refreshed_at"] is None
    assert results["open_issues"]["state"] == "deadline"
    assert _payload(live, pub, cache) is None


def test_results_finished_after_the_deadline_are_not_kept(live, pub, upstream, cache, monkeypatch):
    from src.artifacts import fetch_live

    _refresh(live, pub)
    monkeypatch.setattr(live, "next_allowed_at", lambda *_a, **_k: None)
    real_sql = fetch_live._sql
    now = {"t": time.monotonic()}
    monkeypatch.setattr(fetch_live, "_clock", lambda: now["t"])

    def late_sql(ctx, run):
        out = real_sql(ctx, run)
        now["t"] += 10_000
        return out

    monkeypatch.setattr(fetch_live, "_sql", late_sql)
    upstream.answer = Upstream.ok(incomplete=True)
    again = _refresh(live, pub)["open_issues"]
    assert again["state"] == "deadline" and again["stale"] is True
    stored = _payload(live, pub, cache)["results"]["open_issues"]
    assert stored["completeness"]["complete"] is True


def test_ask_agnes_reads_fetched_numbers_from_the_cache_only(live, pub, upstream, runner, monkeypatch):
    from src.artifacts import agent_access

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    with pytest.raises(ArtifactError) as missing:
        agent_access.read_query(
            pub, "open_issues", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
        )
    assert missing.value.code == "no_snapshot"
    assert upstream.calls == [] and runner.calls == []

    _refresh(live, pub)
    upstream.check = PassthroughOutcome(FORBIDDEN, "grant_denied", "no grant", source_id="src-gh")
    read = agent_access.read_query(
        pub, "open_issues", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
    )
    assert read["rows"] == [] and read["error"]


def test_view_as_cannot_refresh_or_read_fetched_numbers(live, pub, upstream, monkeypatch):
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr("src.source_access.principal.is_view_as", lambda _user: True)
    with pytest.raises(SourceAccessRefusal):
        live.refresh_viewer(pub, viewer=VIEWER)
    with pytest.raises(SourceAccessRefusal):
        live.snapshot(pub, "open_issues", viewer=VIEWER)
    assert upstream.calls == []


def test_an_agent_driven_session_cannot_read_fetched_numbers(live, pub, upstream, monkeypatch):
    from src.source_access.refusals import SourceAccessRefusal

    def refuse(_request, _user):
        raise SourceAccessRefusal("principal_unresolvable")

    monkeypatch.setattr(session_origin, "assert_session_reads_as_person", refuse)
    monkeypatch.setattr("app.auth.session_binding.request_chat_session_id", lambda _request, _user: "s1")
    with pytest.raises(SourceAccessRefusal):
        live.require_person_session(pub, VIEWER, object())


def test_a_refresh_without_a_reader_id_is_refused(live, pub, upstream):
    with pytest.raises(ArtifactError) as exc:
        live.refresh_viewer(pub, viewer={"email": "b@example.com"})
    assert exc.value.code == "principal_not_supported"
    assert upstream.calls == []


def test_filtered_runs_never_run_a_query_over_fetches(live, pub, upstream):
    from src.artifacts.filtered_runs import FilteredRuns

    with pytest.raises(ArtifactError) as exc:
        FilteredRuns(live).plan(pub, "open_issues", {"state": "open"}, None, VIEWER)
    assert exc.value.code == "not_filterable"
    assert upstream.calls == []


def test_an_authorization_failure_wins_over_a_transient_one_in_any_order(live, two_pub, upstream, monkeypatch):
    _refresh(live, two_pub)
    _due_now(live, monkeypatch)
    upstream.answers = {
        "t-search_issues": PassthroughOutcome(UPSTREAM_ERROR, "upstream_failed", "down", source_id="src-gh"),
        "t-search_prs": PassthroughOutcome(NEEDS_CONNECTION, "upstream_auth_rejected", "sign in", source_id="src-gh"),
    }

    again = _refresh(live, two_pub)["open_issues"]
    assert again["rows"] == [] and again["stale"] is False
    assert again["error_connection"] == "github"


def test_a_token_refresh_during_the_run_keeps_the_results(live, real_pub, upstream, registry):
    upstream.on_call = lambda: registry.tokens.upsert("src-gh", "u2", "access-new", refresh_token="refresh-new")

    results = _refresh(live, real_pub)
    assert results["open_issues"]["rows"] == [[2, 1800003]]
    assert live.snapshot(real_pub, "open_issues", viewer=VIEWER)["rows"] == [[2, 1800003]]


def test_a_disconnect_and_reconnect_is_a_cache_miss(live, real_pub, upstream, registry):
    _refresh(live, real_pub)
    registry.tokens.delete("src-gh", "u2")
    registry.tokens.upsert("src-gh", "u2", "access-other", refresh_token="refresh-other")

    assert live.snapshot(real_pub, "open_issues", viewer=VIEWER) is None


def test_a_binding_change_keeps_catalog_rows_and_refuses_the_fetch_query_by_its_state(
    live, real_pub, upstream, registry
):
    _refresh(live, real_pub)
    registry.tool("search_issues", enabled=False)

    assert live.snapshot(real_pub, "revenue", viewer=VIEWER)["rows"] == [[1]]
    fetched = live.snapshot(real_pub, "open_issues", viewer=VIEWER)
    assert fetched is not None and fetched["rows"] == []
    assert fetched["refusal"]["kind"] == "forbidden"
    entry = next(q for q in live.manifest_for(real_pub, viewer=VIEWER)["queries"] if q["name"] == "open_issues")
    assert entry["refusal"]["kind"] == "forbidden"


def test_a_binding_change_mid_run_does_not_strand_the_catalog_rows(live, real_pub, upstream, registry):
    upstream.on_call = lambda: registry.tool("search_issues")

    results = _refresh(live, real_pub)
    assert results["open_issues"]["rows"] == [] and results["open_issues"]["state"] == "changed"
    assert live.snapshot(real_pub, "revenue", viewer=VIEWER)["rows"] == [[1]]


def test_ask_agnes_computes_a_catalog_query_without_dispatching_fetches(live, real_pub, upstream, runner, monkeypatch):
    from src.artifacts import agent_access

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    read = agent_access.read_query(
        real_pub, "revenue", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
    )
    assert read["rows"] == [[1]] and len(runner.calls) == 1
    assert upstream.calls == []


def test_r11_an_agent_read_of_a_report_with_tool_fetches_keeps_the_kept_path_counted_apart(
    live, real_pub, upstream, runner, monkeypatch, direct_switch
):
    from types import SimpleNamespace

    from src.artifacts import agent_access, compute, ledger_access
    from tests.artifacts.test_compute import _delta, _ledger_accesses

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)

    def no_core(*args, **kwargs):
        raise AssertionError("a report with tool fetches is not computed by the core yet")

    monkeypatch.setattr(compute.ArtifactCompute, "compute_one", no_core)
    live.cache = ledger_access.counted(live.cache, "agent_access")
    request = SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id=None))
    before = _ledger_accesses()
    read = agent_access.read_query(
        real_pub,
        "revenue",
        level="read",
        policy=agent_access.FRESH_WHEN_ENABLED,
        origin=compute.HttpOrigin(request),
        viewer=VIEWER,
        live=live,
        schedule_review=False,
    )
    assert read["rows"] == [[1]] and len(runner.calls) == 1 and upstream.calls == []
    counted = _delta(before, _ledger_accesses())
    assert counted.get(("agent_unsupported", "read"), 0) > 0
    assert not any(consumer == "agent_access" for consumer, _op in counted)
    assert agent_access.computes_on_read(live, real_pub) is False


@pytest.mark.parametrize("given", ["session_origin", "http_origin"])
def test_a_read_that_falls_back_keeps_the_person_session_rule_of_its_declared_origin(
    live, real_pub, upstream, runner, monkeypatch, direct_switch, given
):
    from types import SimpleNamespace

    from src.artifacts import agent_access, compute
    from src.source_access.refusals import SourceAccessRefusal

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    agent_access.read_query(
        real_pub, "revenue", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
    )
    runs = len(runner.calls)
    monkeypatch.setattr("src.source_access.session_origin._get_session", lambda session_id: None)
    request = SimpleNamespace(state=SimpleNamespace(token_payload={}, chat_session_id="shared-session"))
    origin = compute.SessionOrigin("shared-session") if given == "session_origin" else compute.HttpOrigin(request)
    with pytest.raises(SourceAccessRefusal) as refused:
        agent_access.read_query(
            real_pub,
            "revenue",
            level="read",
            policy=agent_access.FRESH_WHEN_ENABLED,
            origin=origin,
            viewer=VIEWER,
            live=live,
            schedule_review=False,
        )
    assert refused.value.reason == "principal_unresolvable" and len(runner.calls) == runs


def test_ask_agnes_carries_completeness_of_fetched_numbers(live, real_pub, upstream, monkeypatch):
    from src.artifacts import agent_access

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    upstream.answer = Upstream.ok(incomplete=True)
    _refresh(live, real_pub)

    read = agent_access.read_query(
        real_pub, "open_issues", level="read", policy="legacy_snapshot", viewer=VIEWER, live=live, schedule_review=False
    )
    assert read["complete"] is False and read["completeness"]["reason"] == "upstream_incomplete"
    assert read["stale"] is False and read["run_date"]


def test_the_deadline_passing_during_the_store_checks_keeps_nothing_fresh(
    live, real_pub, upstream, registry, cache, monkeypatch
):
    from src.artifacts import fetch_live

    _refresh(live, real_pub)
    _due_now(live, monkeypatch)
    now = {"t": time.monotonic(), "late": False}
    monkeypatch.setattr(fetch_live, "_clock", lambda: now["t"])
    lookup = registry.sources.get_by_name

    def slow_lookup(name):
        if now["late"]:
            now["t"] += 10_000
        return lookup(name)

    monkeypatch.setattr(registry.sources, "get_by_name", slow_lookup)
    upstream.answer = Upstream.ok(incomplete=True)
    upstream.on_call = lambda: now.update(late=True)

    again = _refresh(live, real_pub)["open_issues"]
    assert again["state"] == "deadline" and again["stale"] is True
    assert _payload(live, real_pub, cache)["results"]["open_issues"]["completeness"]["complete"] is True


def test_a_refresh_that_acquires_the_lease_after_a_finished_run_does_not_fetch_again(
    live, real_pub, upstream, cache, monkeypatch
):
    upstream.hold = threading.Event()
    at_acquire = threading.Event()
    first_done = threading.Event()
    acquire = cache.lease_acquire
    owner = cache.lease_owner
    lost = {"once": False}

    def contended(name, holder, *, ttl_s):
        if name.startswith(VIEWER_RUN_LEASE_PREFIX):
            raise CoordinationUnavailable("only the fetch lease is contended here")
        if threading.current_thread().name == "second" and not lost["once"]:
            lost["once"] = True
            at_acquire.set()
            first_done.wait(10)
            return False
        return acquire(name, holder, ttl_s=ttl_s)

    def released(name):
        if threading.current_thread().name == "second" and lost["once"] and first_done.is_set():
            return None
        return owner(name)

    monkeypatch.setattr(cache, "lease_acquire", contended)
    monkeypatch.setattr(cache, "lease_owner", released)
    out: dict[str, dict] = {}

    def refresh(tag: str) -> None:
        out[tag] = _refresh(live, real_pub)["open_issues"]

    first = threading.Thread(target=refresh, args=("a",), name="first")
    second = threading.Thread(target=refresh, args=("b",), name="second")
    first.start()
    assert upstream.entered.wait(10)
    second.start()
    assert at_acquire.wait(10)
    upstream.hold.set()
    first.join(30)
    first_done.set()
    second.join(30)

    assert len(upstream.calls) == 1
    assert out["b"]["rows"] == [[2, 1800003]]


def test_artifact_data_lists_a_fetch_key_column_only_when_declared():
    from app.api.artifacts_models import ArtifactDataFetch
    from src.artifacts.fetch_live import manifest_fetches
    from src.artifacts.queries import parse_manifest

    keyed = copy.deepcopy(BUNDLE)
    keyed["fetches"][0]["key_column"] = "month"
    plain, declared = manifest_fetches(parse_manifest(BUNDLE)), manifest_fetches(parse_manifest(keyed))
    assert "key_column" not in plain[0]
    assert ArtifactDataFetch.model_validate(declared[0]).key_column == "month"


def test_artifact_data_shows_own_completeness_only_past_the_hold_and_session_gates(
    live, real_pub, upstream, monkeypatch
):
    from app.api import artifacts as api
    from src.source_access.refusals import SourceAccessRefusal

    _refresh(live, real_pub)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: live)
    monkeypatch.setattr("src.artifacts.audience.require_audience", lambda pub, **kw: None)
    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)

    def entry(request=None):
        out = api.get_data(request=request, ctx=(VIEWER, real_pub, "read"), svc=None)
        assert [f["name"] for f in out["fetches"]] == ["issues"]
        return next(q for q in out["queries"] if q["name"] == "open_issues")

    assert entry()["completeness"]["complete"] is True

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: {"state": "pending"})
    held = entry()
    assert "completeness" not in held and held["row_count"] is None

    def refuse(_request, _user):
        raise SourceAccessRefusal("principal_unresolvable")

    monkeypatch.setattr("src.artifacts.code_review.viewer_hold", lambda *_a, **_k: None)
    monkeypatch.setattr(session_origin, "assert_session_reads_as_person", refuse)
    monkeypatch.setattr("app.auth.session_binding.request_chat_session_id", lambda _request, _user: "s1")
    gated = entry(object())
    assert "completeness" not in gated and gated["row_count"] is None


def test_a_reconnect_in_place_changes_the_binding_and_a_token_refresh_does_not(live, real_pub, upstream, registry):
    _refresh(live, real_pub)
    registry.tokens.upsert("src-gh", "u2", "access-refreshed", refresh_token="refresh-u2")
    assert live.snapshot(real_pub, "open_issues", viewer=VIEWER)["rows"] == [[2, 1800003]]

    registry.tokens.upsert("src-gh", "u2", "access-other-account", reconnected=True)
    assert live.snapshot(real_pub, "open_issues", viewer=VIEWER) is None


def test_a_catalog_only_refresh_in_the_middle_does_not_drop_the_fetch_result(live, real_pub, upstream, cache):
    upstream.hold = threading.Event()
    out: dict[str, dict] = {}

    def full() -> None:
        out["full"] = _refresh(live, real_pub)

    worker = threading.Thread(target=full)
    worker.start()
    assert upstream.entered.wait(10)
    live.refresh_viewer(real_pub, viewer=VIEWER, include_fetches=False)
    upstream.hold.set()
    worker.join(30)

    assert out["full"]["open_issues"]["rows"] == [[2, 1800003]]
    assert _payload(live, real_pub, cache)["results"]["open_issues"]["rows"] == [[2, 1800003]]
    assert live.snapshot(real_pub, "open_issues", viewer=VIEWER)["rows"] == [[2, 1800003]]
    assert live.snapshot(real_pub, "revenue", viewer=VIEWER)["rows"] == [[1]]


def test_a_run_whose_fence_was_overtaken_does_not_overwrite_the_newer_entry(live, real_pub, upstream, registry, cache):
    from src.artifacts import fetch_live

    manifest = live.manifest(real_pub)
    plan = fetch_live.plan(live, real_pub, manifest, VIEWER)
    lease = fetch_live._lease_name(plan)
    key = fetch_live.cache_key(real_pub, manifest, VIEWER, plan.key_part)

    def overtaken() -> None:
        fence = cache.permit_add(fetch_live._fence_key(lease), ttl_s=600)
        newer = {"refreshed_at": "", "committed_at": "", "run_id": "later", "fence": fence, "results": {}}
        cache.kv_set(key, json.dumps(newer), ttl_s=600)

    upstream.on_call = overtaken
    _refresh(live, real_pub)
    assert _payload(live, real_pub, cache)["run_id"] == "later"


def test_the_deadline_passing_while_waiting_for_the_store_lock_keeps_nothing_fresh(
    live, real_pub, upstream, cache, monkeypatch
):
    from src.artifacts import fetch_live

    _refresh(live, real_pub)
    _due_now(live, monkeypatch)
    now = {"t": time.monotonic()}
    monkeypatch.setattr(fetch_live, "_clock", lambda: now["t"])
    lock = live.data_repo.lock_viewer_cache

    def slow_lock(conn, key):
        lock(conn, key)
        if key.startswith("artfetch:"):
            now["t"] += 10_000

    monkeypatch.setattr(live.data_repo, "lock_viewer_cache", slow_lock)
    upstream.answer = Upstream.ok(incomplete=True)

    again = _refresh(live, real_pub)["open_issues"]
    assert again["state"] == "deadline"
    assert _payload(live, real_pub, cache)["results"]["open_issues"]["completeness"]["complete"] is True


def test_a_shorter_refresh_interval_never_strands_fresh_results_behind_an_old_fence(
    svc, repos, live, upstream, registry, cache, limits, monkeypatch
):
    from src.artifacts import fetch_live

    pub = _artifact(svc, repos, mode="viewer", queries=copy.deepcopy(BUNDLE), refresh_min_interval_s=60)
    store_clock = {"t": time.monotonic()}
    monkeypatch.setattr(cache, "_now", lambda: store_clock["t"])
    _due_now(live, monkeypatch)
    limits["min_refresh_interval_s"] = 30 * 86400
    _refresh(live, pub)
    _refresh(live, pub)
    assert _payload(live, pub, cache)["fence"] == 2

    limits["min_refresh_interval_s"] = 3600
    run_clock = {"t": time.monotonic()}
    monkeypatch.setattr(fetch_live, "_clock", lambda: run_clock["t"])
    upstream.on_call = lambda: run_clock.update(t=run_clock["t"] + 10_000)
    _refresh(live, pub)
    assert _payload(live, pub, cache)["fence"] == 2

    store_clock["t"] += 3 * 3600
    monkeypatch.setattr(fetch_live, "_clock", time.monotonic)
    upstream.on_call = None
    upstream.answer = Upstream.ok(incomplete=True)
    _refresh(live, pub)
    stored = _payload(live, pub, cache)
    assert stored["fence"] == 4
    assert stored["results"]["open_issues"]["completeness"]["complete"] is False


def test_a_catalog_only_refresh_never_delays_a_due_fetch_refresh(live, real_pub, upstream, cache):
    from datetime import UTC, datetime, timedelta

    from src.artifacts import fetch_live

    _refresh(live, real_pub)
    manifest = live.manifest(real_pub)
    part = fetch_live.current_key_part(live, real_pub, manifest, VIEWER)
    key = fetch_live.cache_key(real_pub, manifest, VIEWER, part)
    payload = json.loads(cache.kv_get(key))
    payload["refreshed_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    cache.kv_set(key, json.dumps(payload), ttl_s=3600)
    live.refresh_viewer(real_pub, viewer=VIEWER, include_fetches=False)

    assert live.next_allowed_at(real_pub, VIEWER) is None
    assert live.can_refresh(real_pub, VIEWER) is True


def _progress(live, pub, viewer=VIEWER):
    from src.artifacts import fetch_live

    return fetch_live.progress_for(live, pub, live.manifest(pub), viewer)


def test_a_running_fetch_records_progress_under_its_own_run_and_clears_it(live, real_pub, upstream, cache):
    from src.artifacts import fetch_live, fetch_progress

    upstream.hold = threading.Event()
    out: dict = {}
    worker = threading.Thread(target=lambda: out.update(_refresh(live, real_pub)), name="first")
    worker.start()
    assert upstream.entered.wait(10)

    def running():
        current = _progress(live, real_pub)
        return current if current["state"] == "running" else None

    progress = wait_until(running, timeout=10)
    assert progress is not None and progress["phase"] == "fetching"
    assert progress["fetches"] == [
        {"name": "issues", "source": "github", "pages_received": 0, "pages_expected": None, "state": "running"}
    ]
    assert "run_id" not in progress and "fence" not in progress
    assert _progress(live, real_pub, OTHER) == {"state": "idle"}
    lease = fetch_live._lease_name(fetch_live.plan(live, real_pub, live.manifest(real_pub), VIEWER))
    owner = cache.lease_owner(lease)
    key = fetch_progress.progress_key(lease, owner)
    assert json.loads(cache.kv_get(key))["run_id"] == owner

    upstream.hold.set()
    worker.join(30)
    assert out["open_issues"]["rows"] == [[2, 1800003]]
    assert _progress(live, real_pub) == {"state": "idle"}
    wait_until(lambda: cache.kv_get(key) is None, timeout=10)


def test_a_failing_progress_store_never_fails_the_run(live, real_pub, upstream, cache, monkeypatch):
    real_set = cache.kv_set

    def failing(key, value, *, ttl_s):
        if ":progress:" in key:
            raise RuntimeError("store down")
        return real_set(key, value, ttl_s=ttl_s)

    monkeypatch.setattr(cache, "kv_set", failing)
    assert _refresh(live, real_pub)["open_issues"]["rows"] == [[2, 1800003]]


def _timing_of(entry: dict) -> tuple:
    return entry["result_duration_ms"], entry["last_attempt_duration_ms"], entry["last_attempt_status"]


def test_each_query_over_fetches_reports_the_fetch_time_plus_only_its_own_sql(live, svc, repos, upstream, monkeypatch):
    from src.artifacts import fetch_live, query_timing

    bundle = copy.deepcopy(BUNDLE)
    bundle["queries"] = [
        {"name": "fast", "sql": "SELECT count(*) AS n FROM issues", "over": "fetches"},
        {"name": "slow", "sql": "SELECT sum(id) AS n FROM issues", "over": "fetches"},
    ]
    pub = _artifact(svc, repos, mode="viewer", queries=bundle)
    ticks = iter([0.0, 1.0])
    monkeypatch.setattr(query_timing, "_clock", lambda: next(ticks, 999.0))

    def timed_sql(ctx, run):
        row = {"columns": ["n"], "rows": [[1]], "row_count": 1, "truncated": False}
        return {"fast": {**row, "duration_ms": 10}, "slow": {**row, "duration_ms": 30000}}

    monkeypatch.setattr(fetch_live, "_sql", timed_sql)
    results = _refresh(live, pub)

    assert _timing_of(results["fast"]) == (1010, 1010, "succeeded")
    assert _timing_of(results["slow"]) == (31000, 31000, "succeeded")


def test_a_fetch_batch_refused_at_commit_keeps_the_measured_attempt():
    from types import SimpleNamespace

    from src.artifacts import fetch_live

    query = SimpleNamespace(name="q", over_fetches=True)
    ctx = fetch_live.Context(
        live=None,
        artifact={"id": "a1"},
        manifest=SimpleNamespace(queries=(query,), fetches=()),
        viewer={"id": "u1"},
        plan=SimpleNamespace(run_date=date(2026, 12, 1), binding="b", run_key="k"),
        previous={},
        prior_refreshed_at=None,
        attempt="2026-12-01T10:00:00+00:00",
        expires_at="2026-12-02T10:00:00+00:00",
        deadline=0.0,
    )
    measured = {
        "q": {
            "rows": [[1]],
            "error": None,
            "refreshed_at": ctx.attempt,
            "result_duration_ms": 1000,
            "last_attempt_duration_ms": 1000,
            "last_attempt_status": "succeeded",
        }
    }

    out = fetch_live.Batch({}, ctx).commit(None, measured)["q"]

    assert out["error"] and out["rows"] == []
    assert _timing_of(out) == (None, 1000, "failed")


def test_a_catalog_only_refresh_leaves_the_query_over_fetches_not_run(live, pub, upstream):
    from src.artifacts.reader_data_status import query_states

    live.refresh_viewer(pub, viewer=VIEWER, include_fetches=False)
    manifest = live.manifest_for(pub, viewer=VIEWER)
    entry = {q["name"]: q for q in manifest["queries"]}["open_issues"]
    assert entry["last_attempt_at"] is None and entry["refreshed_at"] is None
    states = {q["name"]: q["state"] for q in query_states(manifest)}
    assert states == {"open_issues": "not_run", "revenue": "ready"}
