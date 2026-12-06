"""API tests for /api/admin/session-analysis.

``seeded_app`` is a DICT (see tests/conftest.py): ``client`` is a ready
TestClient over the session-shared app, and ``admin_token`` / ``analyst_token``
are minted JWTs. Never wrap it in ``TestClient(...)`` and never build the app
in a fixture — ``tests/test_shared_app_contract.py`` enforces that.

NOTE on the backfill/estimate shape: the task-10 brief's original design
(``pending``/``_pending_conversation_count``) assumed a ``chat_sessions_repo()``
factory and count method that do not exist. Per the corrected design, the
estimate route reports only what is knowable without new repository
plumbing: ``model``, ``per_conversation_usd`` (from ``src.llm_pricing``),
``analyzed_count`` (``session_facets_repo().count_rows(None)``), an optional
``estimated_usd`` computed from a caller-supplied ``conversations`` query
parameter (``None`` when omitted — never a fabricated total), and ``enabled``.
"""

import pytest


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        pytest.param("GET", "/api/admin/session-analysis/summary", id="summary"),
        pytest.param("GET", "/api/admin/session-analysis/audit", id="audit"),
        pytest.param("GET", "/api/admin/session-analysis/tools", id="tools"),
        pytest.param("GET", "/api/admin/session-analysis/facets", id="facets"),
        pytest.param("POST", "/api/admin/session-analysis/backfill/estimate", id="backfill_estimate"),
        pytest.param("GET", "/api/admin/session-analysis/prompt-disclosure", id="prompt_disclosure"),
        pytest.param("GET", "/api/admin/session-analysis/facets/analyst/th-1/extraction", id="extraction"),
        pytest.param("POST", "/api/admin/session-analysis/facets/analyst/th-1/reextract", id="reextract"),
        pytest.param("POST", "/api/admin/session-analysis/facets/chat/th-1/capture", id="capture"),
    ],
)
def test_route_refuses_an_anonymous_caller(seeded_app, method, path):
    resp = seeded_app["client"].request(method, path)
    assert resp.status_code == 401


def test_summary_rejects_a_non_admin(seeded_app):
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/summary",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403


def test_summary_reports_disabled_without_failing(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    monkeypatch.setattr(mod, "get_session_analysis_clustering_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo(taxonomy_live=False))
    resp = seeded_app["client"].get("/api/admin/session-analysis/summary", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False
    assert resp.json()["taxonomy"] == {"available": False, "reason": "session analysis is not enabled"}


def test_summary_returns_aggregates(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/summary?days=30",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert body["enabled"] is True
    assert body["total"] == 2
    assert body["succeeded"] == 1
    assert body["taxonomy"] == {"available": True, "reason": None}
    assert body["by_category"][0]["category_name"] == "Data analysis"
    assert body["by_theme"][0]["theme_name"] == "Analytics"


def test_days_parameter_is_bounded(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    assert (
        seeded_app["client"]
        .get("/api/admin/session-analysis/summary?days=0", headers=_auth(seeded_app["admin_token"]))
        .status_code
        == 422
    )


def test_facets_list_passes_filters_through(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    repo = _FakeRepo()
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: repo)
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/facets"
            "?source=chat&category=data-analysis&succeeded=false"
            "&sentiment=frustrated&failure_type=tool_error&flag=any&days=7&agent_id=agent-sales",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )

    passed = dict(repo.last_list)
    since = passed.pop("since")
    assert passed == {
        "source": "chat",
        "category": "data-analysis",
        "succeeded": False,
        "sentiment": "frustrated",
        "failure_type": "tool_error",
        "flag": "any",
        "limit": 50,
        "offset": 0,
        # Unset here: the sessions browser sets it to deep-link ONE
        # conversation's facets, and nothing else passes it.
        "thread_id": None,
        "agent_id": "agent-sales",
        "q": None,
        "theme": None,
        "topic": None,
        "signal": None,
        "memory_reached": False,
    }
    # `days` becomes a concrete window at the route, so every route sharing
    # `_since` agrees on it rather than each computing its own.
    assert since is not None

    # `total` rides along with the page. Without it the drill-through cannot
    # tell a full last page from a truncated one, so it cannot page at all.
    assert body["total"] == 7
    assert body["limit"] == 50 and body["offset"] == 0


def test_facets_defaults_leave_every_filter_unset(seeded_app, monkeypatch):
    """A bare call must not silently apply a window or the flagged filter.

    The drill-through's default view is "everything analysed"; a default
    `days` here would make the list disagree with the row count the operator
    just clicked on the overview.
    """
    import app.api.admin_session_analysis as mod

    repo = _FakeRepo()
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: repo)
    seeded_app["client"].get(
        "/api/admin/session-analysis/facets",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert repo.last_list["since"] is None
    assert repo.last_list["flag"] is None
    assert repo.last_list["sentiment"] is None


def test_audit_reports_stage_one_quality(seeded_app, monkeypatch):
    """The audit answers "can these numbers be trusted", and says which
    confidence threshold it used rather than leaving the reader to guess."""
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/audit?days=30",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )

    assert body["enabled"] is True
    assert body["total"] == 10
    assert body["low_confidence"] == 3
    assert body["contradictions"] == 1
    assert body["unplaced"] == 2
    assert body["taxonomy"]["available"] is True
    assert body["verdict_only"] == 8
    assert body["low_confidence_below"] == 0.6


def test_tools_reports_most_used(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/tools",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert body["rows"][0] == {"tool": "query", "calls": 9}


def test_backfill_estimate_reports_cost_without_a_conversations_param(seeded_app, monkeypatch):
    """No ``conversations`` query param -> no fabricated total.

    ``estimated_usd`` must be omitted or ``null`` — the corrected design's
    whole point is that a fabricated total would be worse than none.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .post("/api/admin/session-analysis/backfill/estimate", headers=_auth(seeded_app["admin_token"]))
        .json()
    )
    assert body["model"] == "test-model"
    assert body["per_conversation_usd"] > 0
    assert body["analyzed_count"] == 2  # _FakeRepo.count_rows(None) == 2
    assert body.get("estimated_usd") is None
    assert body["enabled"] is True


def test_backfill_estimate_uses_the_conversations_param_when_given(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .post(
            "/api/admin/session-analysis/backfill/estimate?conversations=1000",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert body["estimated_usd"] == pytest.approx(body["per_conversation_usd"] * 1000)


def test_backfill_estimate_reports_disabled_without_failing(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/backfill/estimate", headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False


_CFG = {
    "model": "test-model",
    "corpora": ("chat", "analyst"),
    "max_conversations_per_run": 500,
    "max_concurrent": 8,
}


class _FakeRepo:
    def __init__(self, *, taxonomy_live=True):
        self.last_list = None
        self._taxonomy_live = taxonomy_live

    def taxonomy_live(self):
        return self._taxonomy_live

    def summary(self, since, source, **_audience):
        return {
            "total": 2,
            "succeeded": 1,
            "technical_failures": 1,
            "behavioral_failures": 0,
            "probes": 0,
            "by_theme": [
                {
                    "theme_id": "th-1",
                    "theme_name": "Analytics",
                    "total": 2,
                    "succeeded": 1,
                    "tokens": 0,
                    "cost": 0.0,
                    "tool_errors": 0,
                }
            ],
            "by_category": [
                {
                    "category_id": "cat-1",
                    "category_name": "Data analysis",
                    "theme_id": "th-1",
                    "theme_name": "Analytics",
                    "total": 2,
                    "succeeded": 1,
                    "tokens": 0,
                    "cost": 0.0,
                    "tool_errors": 0,
                }
            ],
            "by_failure_type": [{"failure_type": "tool_error", "total": 1}],
            "by_sentiment": [{"user_sentiment": "neutral", "total": 2}],
            "by_source": [{"source": "chat", "total": 2, "succeeded": 1}],
        }

    def daily_trend(self, since, source, **_audience):
        return [
            {"day": "2026-09-14", "total": 1, "succeeded": 1},
            {"day": "2026-09-15", "total": 1, "succeeded": 0},
        ]

    def audience(self, since, source, **_audience):
        return {}

    def brain_use(self, since, source, **_audience):
        from src.session_analysis.brain_use import summarise

        return summarise([])

    def list_facets(
        self,
        *,
        source,
        category,
        succeeded,
        limit,
        offset,
        sentiment=None,
        failure_type=None,
        since=None,
        flag=None,
        thread_id=None,
        agent_id=None,
        q=None,
        theme=None,
        topic=None,
        signal=None,
        memory_reached=False,
        **_audience,
    ):
        self.last_list = {
            "source": source,
            "category": category,
            "succeeded": succeeded,
            "limit": limit,
            "offset": offset,
            "sentiment": sentiment,
            "failure_type": failure_type,
            "since": since,
            "flag": flag,
            "thread_id": thread_id,
            "agent_id": agent_id,
            "q": q,
            "theme": theme,
            "topic": topic,
            "signal": signal,
            "memory_reached": memory_reached,
        }
        return []

    def count_facets(
        self,
        *,
        source,
        category,
        succeeded,
        sentiment=None,
        failure_type=None,
        since=None,
        flag=None,
        thread_id=None,
        agent_id=None,
        q=None,
        theme=None,
        topic=None,
        signal=None,
        memory_reached=False,
        **_audience,
    ):
        return 7

    def audit(self, since, source):
        return {
            "total": 10,
            "low_confidence": 3,
            "contradictions": 1,
            "unplaced": 2,
            "unlabelled": 0,
            "verdict_only": 8,
            "flagged": 5,
            "low_confidence_below": 0.6,
        }

    def tool_usage(self, since, source, limit=12):
        return [{"tool": "query", "calls": 9}, {"tool": "schema", "calls": 2}]

    def count_rows(self, source):
        return 2


def test_summary_carries_the_daily_trend(seeded_app, monkeypatch):
    """The page's sparklines are fed from `by_day`.

    Without it the trend cards render an empty state while the aggregate
    panels below show data — a page that looks broken rather than idle.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/summary?days=30",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert [d["day"] for d in body["by_day"]] == ["2026-09-14", "2026-09-15"]
    assert body["by_day"][0]["succeeded"] == 1


def test_the_estimate_reads_the_pinned_model_while_the_feature_is_off(seeded_app, monkeypatch):
    """This route is for sizing a spend BEFORE enabling the feature.

    `get_session_analysis_config()` returns None while it is off, so taking
    the pin from there would price the global `ai:` model and quote a figure
    the drivers will not charge the moment someone turns it on.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    monkeypatch.setattr(mod, "extractor_model", lambda _e: "")  # provider will not say, so the pin must win
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "pinned-cheap-model" if keys[-1] == "model" else default,
    )
    body = (
        seeded_app["client"]
        .post(
            "/api/admin/session-analysis/backfill/estimate",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert body["enabled"] is False
    assert body["model"] == "pinned-cheap-model"


def test_run_now_reports_an_unconfigured_llm_instead_of_500ing(seeded_app, monkeypatch):
    """`build_facets_processor` raises two different exception types.

    RuntimeError when session analysis is off for the analyst corpus, and —
    from `create_extractor_from_env_or_config` underneath it — ValueError when
    no LLM is configured at all. Catching only the first would 500 the "Run
    now" button on exactly the instance that has the feature enabled and no
    LLM wired, which is an operator-fixable state, not a server fault.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(
        mod,
        "get_session_analysis_config",
        lambda: {"model": "", "corpora": ["analyst"], "max_conversations_per_run": 500, "max_concurrent": 8},
    )

    def _boom() -> None:
        raise ValueError("LLM not configured. Add an ai: block to instance.yaml")

    monkeypatch.setattr("services.session_processors.facets.build_facets_processor", _boom)

    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/run?corpus=analyst",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["started"] == []
    reasons = [s.get("reason", "") for s in body["detail"]]
    assert any("LLM not configured" in r for r in reasons), body


def test_the_window_is_the_same_instant_for_every_route_in_a_request_cycle():
    """The page fires summary, audit, facets and tools together.

    Sharing the arithmetic is not enough to make them agree: each call
    evaluates `now()` at its own instant, so a conversation sitting exactly
    on the boundary could be inside one response and outside another — the
    audit disagreeing with the aggregate beside it about a single row.
    Truncating to the UTC day makes repeated calls return one instant.
    """
    from app.api.admin_session_taxonomy_health import window_since as _since

    assert _since(30) == _since(30)
    a = _since(7)
    assert a.hour == a.minute == a.second == a.microsecond == 0


def test_a_window_covers_exactly_that_many_calendar_days():
    """Pin the START DATE, not the gap between two windows.

    The first version of this test asserted only that `_since(7)` and
    `_since(30)` were 23 days apart — a property that holds whether or not
    the window is off by one, which is why it passed while "last 7 days"
    reached back over EIGHT calendar dates. Today counts as one of the days,
    so a 7-day window starts 6 midnights ago.
    """
    from datetime import UTC, datetime, timedelta

    from app.api.admin_session_taxonomy_health import window_since as _since

    today = datetime.now(UTC).date()
    for days in (1, 7, 30, 90):
        since = _since(days)
        assert since.date() == today - timedelta(days=days - 1), f"{days}d window starts on the wrong date"
        # Inclusive lower bound (`conversation_start >= since`) over whole
        # days, so the count of dates the window can touch IS `days`.
        assert (today - since.date()).days + 1 == days


def test_the_drill_through_is_audited_not_exempt():
    """Reading other people's conversations must leave a trail (CWE-778).

    `/facets` returns per-conversation prose ABOUT OTHER USERS — task
    summaries, failure detail, what the user said. `exempt:ui_support` is
    defined in `src/audit_posture.py` as "list/lookup backing a page, no
    sensitive content", which this is not, and the directly comparable route
    (`GET /api/admin/sessions/list` -> `admin.sessions_browse`) is cataloged.

    Pinned because the exemption was in place and silent: the endpoint
    predates the drill-through, so nothing rendered this content until the
    page started to, and a posture guard that only asks "is a value declared"
    cannot notice a declaration going stale.
    """
    from src.audit_events import is_cataloged
    from src.audit_posture import READ_POSTURE

    declared = READ_POSTURE["GET /api/admin/session-analysis/facets"]
    assert not declared.startswith("exempt:"), f"the cross-user drill-through is exempt from auditing ({declared})"
    assert is_cataloged(declared)


def test_the_aggregate_routes_stay_exempt():
    """The counterpart: routes that carry NO conversation content should not
    grow an audit row each time a dashboard polls them. Auditing everything
    is the same as auditing nothing — the trail has to stay readable."""
    from src.audit_posture import READ_POSTURE

    for route in (
        "GET /api/admin/session-analysis/summary",
        "GET /api/admin/session-analysis/audit",
        "GET /api/admin/session-analysis/tools",
        "GET /api/admin/session-analysis/status",
    ):
        assert READ_POSTURE[route].startswith("exempt:"), f"{route} carries only aggregates"


def test_the_estimate_quotes_a_backlog_above_its_measured_cost(seeded_app, monkeypatch):
    """The estimate must err HIGH, in both directions it can be wrong.

    Input has no token cap, only `MAX_TRANSCRIPT_CHARS`, and chars-to-tokens
    has no fixed ratio — so this half is empirical, and the assertion is only
    that it clears the measured ceiling. The char cap is what makes that safe
    to size against: input SATURATES rather than trailing off. Measured
    against real Claude Code transcripts (2026-09-16, claude-haiku-4-5): 2889
    input mean, 2943 max. The original 2000/400 under-quoted a real backlog by
    ~10%, which is the wrong direction for a guardrail — `src/llm_pricing.py`
    prices an unknown model at the most expensive tier precisely so a guess
    stops work sooner rather than later.
    """
    import app.api.admin_session_analysis as mod

    observed_p90_output = 1700
    assert min(mod._EST_OUTPUT_TOKENS, mod._EST_SIGNALS_OUTPUT_TOKENS) >= observed_p90_output, (
        f"real facet replies reached {observed_p90_output} output tokens at the 90th percentile "
        "(thinking included) — a backlog priced below that would land under the bill"
    )

    observed_max_input = 2943
    assert mod._EST_INPUT_TOKENS >= observed_max_input, (
        f"estimate assumes {mod._EST_INPUT_TOKENS} input tokens but real transcripts "
        f"reached {observed_max_input} — the quote would land under the bill"
    )


def test_run_on_duckdb_does_not_claim_the_chat_corpus_started(seeded_app, monkeypatch):
    """`jobs` is a pre-A3 DuckDB/PG pair, so `enqueue` SUCCEEDS on DuckDB and
    the work is only refused later by the handler.

    Enqueuing anyway made this endpoint answer `started: ["chat"]` on an
    instance where the feature cannot run at all — reporting work that will
    never happen. There is no cost and no data either way; the defect is the
    claim.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(
        mod,
        "get_session_analysis_config",
        lambda: {"model": "", "corpora": ["chat"], "max_conversations_per_run": 500, "max_concurrent": 8},
    )
    monkeypatch.setattr(mod, "_use_pg", lambda: False)

    enqueued: list = []
    monkeypatch.setattr(
        "src.repositories.jobs_repo",
        lambda: type("R", (), {"enqueue": lambda _s, **kw: enqueued.append(kw)})(),
    )

    body = (
        seeded_app["client"]
        .post(
            "/api/admin/session-analysis/run?corpus=chat",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )

    assert body["started"] == [], body
    assert any("Postgres" in s.get("reason", "") for s in body["detail"]), body
    assert enqueued == [], "a job was queued on an instance that cannot run it"


def test_status_labels_the_cadence_in_words(seeded_app, monkeypatch):
    """The card reads "Runs every 1 week", not "Runs every 10080 min".

    Formatted server-side so the duration vocabulary lives in one place
    instead of being re-implemented in the page's JavaScript.
    """
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {**_CFG, "interval_minutes": 10080})
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    c = seeded_app["client"]
    body = c.get("/api/admin/session-analysis/status", headers=_auth(seeded_app["admin_token"])).json()
    assert body["interval_minutes"] == 10080
    assert body["interval_label"] == "1 week"


def test_status_has_no_cadence_label_when_disabled(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    c = seeded_app["client"]
    body = c.get("/api/admin/session-analysis/status", headers=_auth(seeded_app["admin_token"])).json()
    assert body["interval_minutes"] is None
    assert body["interval_label"] is None
    assert body["clustering"]["available"] is False
    assert body["clustering"]["reason"]


def test_status_reports_a_job_failed_on_a_model_the_provider_does_not_serve(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from connectors.llm.exceptions import LLMModelNotFoundError
    from src.repositories import jobs_repo
    from src.session_analysis.extract import FacetExtractionError, provider_refusal

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    c = seeded_app["client"]

    def _status():
        return c.get("/api/admin/session-analysis/status", headers=_auth(seeded_app["admin_token"])).json()

    try:
        raise FacetExtractionError("facet extraction failed") from LLMModelNotFoundError(
            "model 'claude-haiku-5.5' not available for this provider/deployment: Error code: 404"
        )
    except FacetExtractionError as exc:
        refused = provider_refusal(exc, "claude-haiku-5.5")
    job = jobs_repo().enqueue("session-facets", {}, max_attempts=1)
    claimed = jobs_repo().claim_next(kinds=["session-facets"], worker_id="w1", lease_seconds=60)
    jobs_repo().fail(job["id"], "w1", claimed["lease_token"], str(refused))

    failure = _status()["last_failure"]
    assert (failure["corpus"], failure["kind"], failure["model"]) == ("chat", "model_not_found", "claude-haiku-5.5")
    assert failure["at"]

    healthy = jobs_repo().enqueue("session-facets", {})
    claimed = jobs_repo().claim_next(kinds=["session-facets"], worker_id="w1", lease_seconds=60)
    jobs_repo().complete(healthy["id"], "w1", claimed["lease_token"], result={})
    assert _status()["last_failure"] is None


def test_status_adds_up_the_unchanged_skips_the_facets_runs_recorded(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from app.api.admin import record_session_processor_run

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    c = seeded_app["client"]

    def _status():
        return c.get("/api/admin/session-analysis/status", headers=_auth(seeded_app["admin_token"])).json()

    before = _status()["skipped_unchanged_7d"]
    admin = {"id": "admin1"}
    record_session_processor_run(
        admin, "facets", {"store": {"skipped_unchanged": 3, "last_skip_at": "2099-01-01T08:00:00+00:00"}}
    )
    record_session_processor_run(
        admin, "facets", {"store": {"skipped_unchanged": 2, "last_skip_at": "2099-01-01T09:00:00+00:00"}}
    )
    record_session_processor_run(admin, "facets", {"store": {"skipped_unchanged": 0, "last_skip_at": None}})

    body = _status()
    assert body["skipped_unchanged_7d"] == before + 5
    assert body["last_skip_at"] == "2099-01-01T09:00:00+00:00"

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: {**_CFG, "corpora": ("chat",)})
    assert (_status()["skipped_unchanged_7d"], _status()["last_skip_at"]) == (None, None)


# ---------------------------------------------------------------------------
# Prompt disclosure (TEAG-37)
# ---------------------------------------------------------------------------


def test_prompt_disclosure_reports_the_live_prompt_and_vocabularies(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.prompt import SYSTEM_PROMPT
    from src.session_analysis.record import (
        FAILURE_TYPES,
        OUTCOME_TYPES,
        PROMPT_VERSION,
        SENTIMENTS,
        TASK_CATEGORIES,
    )

    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    body = (
        seeded_app["client"]
        .get("/api/admin/session-analysis/prompt-disclosure", headers=_auth(seeded_app["admin_token"]))
        .json()
    )
    assert body["prompt_version"] == PROMPT_VERSION
    assert body["system_prompt"] == SYSTEM_PROMPT
    assert body["task_categories"] == list(TASK_CATEGORIES)
    assert body["outcome_types"] == list(OUTCOME_TYPES)
    assert body["failure_types"] == list(FAILURE_TYPES)
    assert body["sentiments"] == list(SENTIMENTS)


def test_prompt_disclosure_reports_the_signals_generation_when_memory_is_enabled(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.prompt import KNOWLEDGE_SIGNALS_SECTION
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    body = (
        seeded_app["client"]
        .get("/api/admin/session-analysis/prompt-disclosure", headers=_auth(seeded_app["admin_token"]))
        .json()
    )
    assert body["prompt_version"] == SIGNALS_PROMPT_VERSION
    assert KNOWLEDGE_SIGNALS_SECTION in body["system_prompt"]


# ---------------------------------------------------------------------------
# Per-conversation extraction reconstruction (TEAG-37)
# ---------------------------------------------------------------------------


class _FakeExtractionRepo(_FakeRepo):
    def __init__(self, row):
        super().__init__()
        self._row = row

    def list_facets(self, *, thread_id=None, **kwargs):
        if self._row and thread_id == self._row["thread_id"]:
            return [self._row]
        return []


def _facet_row(**overrides):
    row = {
        "source": "analyst",
        "thread_id": "th-1",
        "prompt_version": 1,
        "task_label": "Debug a join",
        "task_summary": "wanted a join fixed",
    }
    row.update(overrides)
    return row


def _fake_record(**overrides):
    from src.session_analysis.record import ConversationRecord

    fields = {
        "source": "analyst",
        "thread_id": "th-1",
        "conversation_start": None,
        "conversation_end": None,
        "transcript": "user: hi\nassistant: hello",
        "messages": (),
        "turn_count": 1,
        "message_count": 2,
        "tool_call_count": 0,
        "tool_names": (),
        "tool_error_count": 0,
        "last_run_status": None,
        "error_types": (),
        "explicit_feedback_rating": None,
        "total_tokens": None,
        "total_cost": None,
        "primary_model": None,
    }
    fields.update(overrides)
    return ConversationRecord(**fields)


def test_extraction_404s_when_no_facet_row_exists(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(None))
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/analyst/missing/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 404


def test_extraction_is_faithful_when_transcript_found_and_prompt_current(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.record import PROMPT_VERSION

    row = _facet_row(prompt_version=PROMPT_VERSION)
    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: _fake_record())
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/analyst/th-1/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "faithful"
    assert body["transcript"] == "user: hi\nassistant: hello"
    assert body["row"]["thread_id"] == "th-1"


def test_extraction_is_faithful_against_the_signals_version_when_memory_is_enabled(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION, Message

    row = _facet_row(prompt_version=SIGNALS_PROMPT_VERSION)
    record = _fake_record(messages=(Message(role="user", content="hi"), Message(role="assistant", content="hello")))
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: record)
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/analyst/th-1/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "faithful"
    assert body["prompt_version"] == SIGNALS_PROMPT_VERSION
    assert body["transcript"] == "[t0] user: hi\n[t1] assistant: hello"


def test_extraction_is_stale_when_prompt_version_has_moved(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    row = _facet_row(prompt_version=0)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: _fake_record())
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/analyst/th-1/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "stale"
    assert "transcript" not in body


def test_extraction_is_gone_when_transcript_cannot_be_located(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    row = _facet_row()
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: None)
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/analyst/th-1/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["state"] == "gone"
    assert body["row"]["thread_id"] == "th-1"
    assert "transcript" not in body


def test_extraction_rejects_an_unknown_source(seeded_app):
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/facets/bogus/th-1/extraction",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 400


def test_locate_chat_record_refuses_when_content_export_is_off(monkeypatch):
    from fastapi import HTTPException

    import app.api.admin_session_analysis as mod
    from app.api.conversations_export import _export_denial_reason
    from src.observability import content_policy

    monkeypatch.setattr(content_policy, "content_export_mode", lambda workload=None: "off")
    with pytest.raises(HTTPException) as exc_info:
        mod._locate_chat_record("th-1")
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == {
        "error": "content_export_disabled",
        "reason": _export_denial_reason("chat"),
    }


def test_locate_chat_record_passes_full_mode_through_without_an_anonymizer(monkeypatch):
    import app.api.admin_session_analysis as mod
    import app.worker.kinds_conversation_export as export_worker
    from src import conversation_export
    from src.observability import content_policy

    captured = {}

    def _fake_records_for_session_ids(bundle, thread_ids, **_kwargs):
        captured["content_mode"] = bundle.content_mode
        captured["anonymizer"] = bundle.anonymizer
        return []

    monkeypatch.setattr(content_policy, "content_export_mode", lambda workload=None: "full")
    monkeypatch.setattr(
        export_worker,
        "_repo_bundle",
        lambda: {"sessions": None, "messages": None, "calls": None, "feedback": None, "memories": None, "users": None},
    )
    monkeypatch.setattr(conversation_export, "records_for_session_ids", _fake_records_for_session_ids)
    assert mod._locate_chat_record("th-1") is None
    assert captured["content_mode"] == "full"
    assert captured["anonymizer"] is None


def test_locate_chat_record_scrubs_through_the_instance_anonymizer_when_pseudonymized(monkeypatch):
    import app.api.admin_session_analysis as mod
    import app.worker.kinds_conversation_export as export_worker
    from src import conversation_export
    from src.observability import content_policy

    captured = {}

    def _fake_records_for_session_ids(bundle, thread_ids, **_kwargs):
        captured["content_mode"] = bundle.content_mode
        captured["anonymizer"] = bundle.anonymizer
        return []

    sentinel_anonymizer = object()
    monkeypatch.setattr(content_policy, "content_export_mode", lambda workload=None: "pseudonymized")
    monkeypatch.setattr(content_policy, "make_export_scrubber", lambda: sentinel_anonymizer)
    monkeypatch.setattr(
        export_worker,
        "_repo_bundle",
        lambda: {"sessions": None, "messages": None, "calls": None, "feedback": None, "memories": None, "users": None},
    )
    monkeypatch.setattr(conversation_export, "records_for_session_ids", _fake_records_for_session_ids)
    assert mod._locate_chat_record("th-1") is None
    assert captured["content_mode"] == "pseudonymized"
    assert captured["anonymizer"] is sentinel_anonymizer


# ---------------------------------------------------------------------------
# Re-extract (TEAG-37)
# ---------------------------------------------------------------------------


def test_reextract_404s_when_transcript_gone(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(_facet_row()))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: None)
    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 404


def test_reextract_409s_when_feature_disabled(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 409


def test_reextract_409s_when_corpus_excluded(seeded_app, monkeypatch):
    """A source dropped from ``session_analysis.corpora`` must not spend an
    LLM call or rewrite its row just because a stale link/row still exists —
    the scheduled drivers already reject an excluded corpus this way; the
    single-conversation path had skipped that check (Devin review, #2742)."""
    import app.api.admin_session_analysis as mod

    chat_only_cfg = {**_CFG, "corpora": ("chat",)}
    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: chat_only_cfg)
    called = []
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: called.append(source))
    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 409
    assert not called, "must reject before touching the record for an excluded corpus"


def test_reextract_runs_extraction_and_persists_the_row(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.deterministic import compute_deterministic
    from src.session_analysis.extract import Facets, LlmFacets
    from src.session_analysis.reconcile import reconcile

    record = _fake_record()
    repo = _FakeExtractionRepo(_facet_row())
    upserted = []
    repo.upsert = lambda row: upserted.append(row) or True

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: repo)
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: record)

    class _FakeExtractor:
        pass

    monkeypatch.setattr(mod, "_build_extractor", lambda cfg: (_FakeExtractor(), "test-model"))
    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    received_knowledge_signals = []

    def _fake_extract_facets(
        rec,
        extractor,
        *,
        model,
        timeout_s=None,
        knowledge_signals=False,
        personal_signals=False,
        brain_definitions=None,
    ):
        received_knowledge_signals.append(knowledge_signals)
        deterministic = compute_deterministic(rec)
        llm = LlmFacets(
            task_summary="s",
            task_label="l",
            task_category="other",
            outcome_type="other",
            task_succeeded=True,
            failure_type="",
            failure_detail="",
            improvement_suggestion="",
            conversation_completed=True,
            user_acknowledgment=False,
            follow_up_question=False,
            task_completed=True,
            user_sentiment="neutral",
            task_success_confidence=0.9,
            explicit_feedback="",
        )
        from datetime import UTC as _UTC
        from datetime import datetime as _datetime

        return Facets(
            record=rec,
            deterministic=deterministic,
            llm=llm,
            reconciled=reconcile(rec, deterministic, llm),
            model=model,
            extracted_at=_datetime.now(_UTC),
        )

    monkeypatch.setattr(mod, "extract_facets", _fake_extract_facets)

    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    assert len(upserted) == 1
    assert upserted[0]["thread_id"] == "th-1"
    assert resp.json()["row"]["thread_id"] == "th-1"
    assert received_knowledge_signals == [False]

    repo.upsert = lambda row: False
    refused = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert refused.status_code == 409


def test_reextract_passes_knowledge_signals_through_when_memory_is_enabled(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    from src.session_analysis.deterministic import compute_deterministic
    from src.session_analysis.extract import Facets, LlmFacets
    from src.session_analysis.reconcile import reconcile

    repo = _FakeExtractionRepo(_facet_row())
    repo.upsert = lambda row: True

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "_repo", lambda: repo)
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: _fake_record())
    monkeypatch.setattr(mod, "_build_extractor", lambda cfg: (object(), "test-model"))
    received = {}

    def _fake_extract_facets(
        rec,
        extractor,
        *,
        model,
        timeout_s=None,
        knowledge_signals=False,
        personal_signals=False,
        brain_definitions=None,
    ):
        received["knowledge_signals"] = knowledge_signals
        deterministic = compute_deterministic(rec)
        llm = LlmFacets(
            task_summary="s",
            task_label="l",
            task_category="other",
            outcome_type="other",
            task_succeeded=True,
            failure_type="",
            failure_detail="",
            improvement_suggestion="",
            conversation_completed=True,
            user_acknowledgment=False,
            follow_up_question=False,
            task_completed=True,
            user_sentiment="neutral",
            task_success_confidence=0.9,
            explicit_feedback="",
        )
        from datetime import UTC as _UTC
        from datetime import datetime as _datetime

        return Facets(
            record=rec,
            deterministic=deterministic,
            llm=llm,
            reconciled=reconcile(rec, deterministic, llm),
            model=model,
            extracted_at=_datetime.now(_UTC),
        )

    monkeypatch.setattr(mod, "extract_facets", _fake_extract_facets)
    resp = seeded_app["client"].post(
        "/api/admin/session-analysis/facets/analyst/th-1/reextract",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    assert received["knowledge_signals"] is True


def test_the_signals_estimate_covers_the_longer_prompt(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    assert mod._EST_SIGNALS_INPUT_TOKENS > mod._EST_INPUT_TOKENS

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    url = "/api/admin/session-analysis/backfill/estimate"
    headers = _auth(seeded_app["admin_token"])
    monkeypatch.setattr(mod, "get_memory_config", lambda: None)
    base = seeded_app["client"].post(url, headers=headers).json()["per_conversation_usd"]
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    signals = seeded_app["client"].post(url, headers=headers).json()["per_conversation_usd"]
    assert signals > base


def test_a_chat_read_with_the_personal_prompt_is_faithful_while_personal_capture_is_on(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod
    import src.corporate_memory.personal_capture as personal_capture
    from src.session_analysis.record import PERSONAL_SIGNALS_PROMPT_VERSION, Message

    row = _facet_row(prompt_version=PERSONAL_SIGNALS_PROMPT_VERSION)
    record = _fake_record(messages=(Message(role="user", content="hi"), Message(role="assistant", content="hello")))
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(personal_capture, "personal_capture_on", lambda: True)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(mod, "_locate_record", lambda source, thread_id: record)
    body = (
        seeded_app["client"]
        .get(
            "/api/admin/session-analysis/facets/chat/th-1/extraction",
            headers=_auth(seeded_app["admin_token"]),
        )
        .json()
    )
    assert (body["state"], body["prompt_version"]) == ("faithful", PERSONAL_SIGNALS_PROMPT_VERSION)


def test_capture_runs_the_jobs_capture_on_the_stored_signals(seeded_app, monkeypatch):
    from dataclasses import replace
    from datetime import UTC as _UTC
    from datetime import datetime as _datetime

    import app.api.admin_session_analysis as mod
    import app.worker.kinds_session_facets as worker
    from src.corporate_memory import capture, llm_client
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION, Message

    ended = _datetime(2026, 11, 4, 14, 55, tzinfo=_UTC)
    refs = [{"kind": "user_taught", "subject": "fiscal year", "turn": 1}]
    row = _facet_row(
        source="chat",
        prompt_version=SIGNALS_PROMPT_VERSION,
        conversation_end=ended,
        knowledge_signals=refs,
    )
    record = _fake_record(
        source="chat",
        conversation_end=ended,
        messages=(Message(role="user", content="hi"), Message(role="assistant", content="hello")),
    )
    calls = []

    def _retry(
        rec, stored_refs, extractor, *, model, arrived_at=None, deadline=None, repo_factory=None, recapture=False
    ):
        calls.append((rec.thread_id, stored_refs, arrived_at, recapture))
        return capture.CaptureStatus.STORED

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: _CFG)
    monkeypatch.setattr(mod, "get_memory_config", lambda: {"enabled": True})
    monkeypatch.setattr(mod, "_repo", lambda: _FakeExtractionRepo(row))
    monkeypatch.setattr(worker, "chat_capture_records", lambda ids: {"th-1": record})
    monkeypatch.setattr(capture, "retry_capture", _retry)
    monkeypatch.setattr(llm_client, "build_memory_extractor", lambda: object())
    url = "/api/admin/session-analysis/facets/chat/th-1/capture"
    headers = _auth(seeded_app["admin_token"])

    resp = seeded_app["client"].post(url, headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "stored", "stored_signals": 1}
    assert calls == [("th-1", refs, ended, True)]

    monkeypatch.setattr(capture, "retry_capture", lambda *args, **kwargs: capture.CaptureStatus.STALE)
    assert seeded_app["client"].post(url, headers=headers).json()["status"] == "unchanged"

    monkeypatch.setattr(worker, "chat_capture_records", lambda ids: {"th-1": replace(record, conversation_end=None)})
    assert seeded_app["client"].post(url, headers=headers).status_code == 409
    assert len(calls) == 1
