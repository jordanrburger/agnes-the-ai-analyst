"""API tests for /api/admin/session-analysis.

``seeded_app`` is a DICT (see tests/conftest.py): ``client`` is a ready
TestClient over the session-shared app, and ``admin_token`` / ``analyst_token``
are minted JWTs. Never wrap it in ``TestClient(...)`` and never build the app
in a fixture — ``tests/test_shared_app_contract.py`` enforces that.

NOTE on the backfill/estimate shape: the task-10 brief's original design
(``pending``/``_pending_conversation_count``) assumed a ``chat_sessions_repo()``
factory and count method that do not exist. Per the corrected design, the
estimate route reports only what is knowable without new repository
plumbing: ``model``, ``per_conversation_usd`` (from ``src.llm_pricing.cost_usd``),
``analyzed_count`` (``session_facets_repo().count_rows(None)``), an optional
``estimated_usd`` computed from a caller-supplied ``conversations`` query
parameter (``None`` when omitted — never a fabricated total), and ``enabled``.
"""

import pytest


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_summary_requires_admin(seeded_app):
    resp = seeded_app["client"].get("/api/admin/session-analysis/summary")
    assert resp.status_code in (401, 403)


def test_summary_rejects_a_non_admin(seeded_app):
    resp = seeded_app["client"].get(
        "/api/admin/session-analysis/summary",
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403


def test_summary_reports_disabled_without_failing(seeded_app, monkeypatch):
    import app.api.admin_session_analysis as mod

    monkeypatch.setattr(mod, "get_session_analysis_config", lambda: None)
    monkeypatch.setattr(mod, "_repo", lambda: _FakeRepo())
    resp = seeded_app["client"].get("/api/admin/session-analysis/summary", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert resp.json()["enabled"] is False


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
    assert body["by_category"][0]["task_category"] == "data-analysis"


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
    seeded_app["client"].get(
        "/api/admin/session-analysis/facets?source=chat&category=data-analysis&succeeded=false",
        headers=_auth(seeded_app["admin_token"]),
    )
    assert repo.last_list == {
        "source": "chat",
        "category": "data-analysis",
        "succeeded": False,
        "limit": 50,
        "offset": 0,
    }


def test_facets_requires_admin(seeded_app):
    resp = seeded_app["client"].get("/api/admin/session-analysis/facets")
    assert resp.status_code in (401, 403)


def test_backfill_estimate_requires_admin(seeded_app):
    resp = seeded_app["client"].post("/api/admin/session-analysis/backfill/estimate")
    assert resp.status_code in (401, 403)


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
    def __init__(self):
        self.last_list = None

    def summary(self, since, source):
        return {
            "total": 2,
            "succeeded": 1,
            "technical_failures": 1,
            "behavioral_failures": 0,
            "by_category": [{"task_category": "data-analysis", "total": 2, "succeeded": 1}],
            "by_failure_type": [{"failure_type": "tool_error", "total": 1}],
            "by_sentiment": [{"user_sentiment": "neutral", "total": 2}],
            "by_source": [{"source": "chat", "total": 2, "succeeded": 1}],
        }

    def daily_trend(self, since, source):
        return [
            {"day": "2026-09-14", "total": 1, "succeeded": 1},
            {"day": "2026-09-15", "total": 1, "succeeded": 0},
        ]

    def list_facets(self, *, source, category, succeeded, limit, offset):
        self.last_list = {
            "source": source,
            "category": category,
            "succeeded": succeeded,
            "limit": limit,
            "offset": offset,
        }
        return []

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
    body = seeded_app["client"].get(
        "/api/admin/session-analysis/summary?days=30",
        headers=_auth(seeded_app["admin_token"]),
    ).json()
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
    monkeypatch.setattr(
        mod, "extractor_model", lambda _e: ""
    )  # provider will not say, so the pin must win
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "pinned-cheap-model" if keys[-1] == "model" else default,
    )
    body = seeded_app["client"].post(
        "/api/admin/session-analysis/backfill/estimate",
        headers=_auth(seeded_app["admin_token"]),
    ).json()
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


def test_the_estimate_never_quotes_under_a_real_conversations_cost(seeded_app, monkeypatch):
    """The estimate must err HIGH, and the bound is knowable, not a guess.

    `MAX_TRANSCRIPT_CHARS` caps the transcript, so input tokens SATURATE
    rather than trailing off. Measured against real Claude Code transcripts
    (2026-09-16, claude-haiku-4-5): 2889 input mean, 2943 max, 446 output max.
    The original 2000/400 under-quoted a real backlog by ~10%, which is the
    wrong direction for a guardrail — `src/llm_pricing.py` prices an unknown
    model at the most expensive tier precisely so a guess stops work sooner
    rather than later.
    """
    import app.api.admin_session_analysis as mod

    observed_max_input, observed_max_output = 2943, 446
    assert mod._EST_INPUT_TOKENS >= observed_max_input, (
        f"estimate assumes {mod._EST_INPUT_TOKENS} input tokens but real transcripts "
        f"reached {observed_max_input} — the quote would land under the bill"
    )
    assert mod._EST_OUTPUT_TOKENS >= observed_max_output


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

    body = seeded_app["client"].post(
        "/api/admin/session-analysis/run?corpus=chat",
        headers=_auth(seeded_app["admin_token"]),
    ).json()

    assert body["started"] == [], body
    assert any("Postgres" in s.get("reason", "") for s in body["detail"]), body
    assert enqueued == [], "a job was queued on an instance that cannot run it"
