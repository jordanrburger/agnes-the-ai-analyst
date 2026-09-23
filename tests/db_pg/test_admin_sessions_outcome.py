"""The sessions browser's Outcome column — stage 2 of #2649.

`usage_session_summary` knows how a session RAN (calls, errors, tokens);
`session_facets` knows how it WENT (succeeded, why it failed, which rule
decided). The listing joins the second onto the first so the page can answer
"did this go well", which no error count can.

Three properties this file exists to pin:

- **Provenance, not filename.** An exported chat conversation is analyzed by
  the chat driver under `source='chat'`; an uploaded laptop session under
  `source='analyst'`. Which one a listing row belongs to is decided by the
  export's own signature — the file is named after the id its turns carry
  (`app/chat/session_export.py`) — exactly as
  `services/session_processors/facets.py` decides it. A file merely *named*
  `chat-something.jsonl` is not provenance.
- **Fail clean, never 500.** `session_facets` is Postgres-only under the A3
  ratchet, but this page works on both backends. On DuckDB the listing must
  still answer 200 and say outcomes are unavailable.
- **Unknown is its own state.** A session with no facet row is neither
  succeeded nor failed, and must not be swept into either filter.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_session(session_file: str, session_id: str, *, username: str = "alice@example.com") -> None:
    """One `usage_session_summary` row, through the factory (both backends)."""
    from src.repositories import usage_repo

    now = datetime.now(UTC)
    usage_repo().upsert_summary(
        {
            "session_file": session_file,
            "session_id": session_id,
            "username": username,
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "active_seconds": 60,
            "wall_seconds": 90,
            "user_messages": 3,
            "tool_calls": 4,
            "tool_errors": 0,
            "primary_model": "claude-sonnet-4-6",
            "input_tokens": 1_000,
            "output_tokens": 200,
        },
        processor_version=2,
    )


def _seed_facet(
    source: str,
    thread_id: str,
    *,
    succeeded: bool = True,
    failure_type: str | None = None,
    category: str = "analysis",
    confidence: float = 0.9,
    signal: str = "explicit_user_feedback",
    label: str = "Quarterly revenue pull",
) -> None:
    from src.repositories import session_facets_repo

    now = datetime.now(UTC)
    session_facets_repo().upsert(
        {
            "source": source,
            "thread_id": thread_id,
            "conversation_start": now - timedelta(minutes=10),
            "conversation_end": now,
            "extracted_at": now,
            "model": "claude-haiku-4-5",
            "prompt_version": 1,
            "task_succeeded": succeeded,
            "failure_type": failure_type,
            "task_category": category,
            "task_success_confidence": confidence,
            "success_signal_source": signal,
            "task_label": label,
            "outcome_type": "delivered" if succeeded else "abandoned",
        }
    )


def _rows(client, token, **params) -> list[dict]:
    resp = client.get(
        "/api/admin/sessions/list",
        headers=_h(token),
        params={"since_minutes": 600, **params},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


def _body(client, token, **params) -> dict:
    resp = client.get(
        "/api/admin/sessions/list",
        headers=_h(token),
        params={"since_minutes": 600, **params},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestTheOutcomeRidesOnTheRow:
    def test_an_analyst_session_carries_its_verdict(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only; the DuckDB path is pinned below")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-1/9f3c.jsonl", "9f3c-session")
        _seed_facet("analyst", "9f3c-session", succeeded=False, failure_type="tool_error", confidence=0.72)

        row = next(r for r in _rows(c, token) if r["session_file"] == "u-1/9f3c.jsonl")
        assert row["outcome"] == {
            "succeeded": False,
            "outcome_type": "abandoned",
            "failure_type": "tool_error",
            "category": "analysis",
            "confidence": 0.72,
            "decided_by": "explicit_user_feedback",
            "label": "Quarterly revenue pull",
            # Carried for the sessions search, which matches the pipeline's
            # own PII-free description before it opens any file.
            "summary": None,
            "source": "analyst",
        }

    def test_an_exported_chat_session_reads_the_chat_corpus(self, seeded_app_both):
        """The chat driver owns an exported conversation, keyed by chat id —
        looking it up under `analyst` would find nothing forever."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-2/chat-abc123.jsonl", "abc123")
        _seed_facet("chat", "abc123", succeeded=True, label="Slack question")

        row = next(r for r in _rows(c, token) if r["session_file"] == "u-2/chat-abc123.jsonl")
        assert row["outcome"]["source"] == "chat"
        assert row["outcome"]["succeeded"] is True

    def test_a_file_only_named_like_an_export_is_still_an_analyst_session(self, seeded_app_both):
        """`chat-quarterly-review.jsonl` uploaded from a laptop carries its own
        session id, so the export signature does not match and the row belongs
        to the analyst corpus — the same test `facets.py` applies."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-3/chat-quarterly-review.jsonl", "7b21-real-session-id")
        _seed_facet("analyst", "7b21-real-session-id", label="Uploaded, not exported")

        row = next(r for r in _rows(c, token) if r["session_file"] == "u-3/chat-quarterly-review.jsonl")
        assert row["outcome"]["source"] == "analyst"
        assert row["outcome"]["label"] == "Uploaded, not exported"

    def test_a_session_with_no_facet_has_no_outcome(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-4/unanalyzed.jsonl", "unanalyzed-id")

        row = next(r for r in _rows(c, token) if r["session_file"] == "u-4/unanalyzed.jsonl")
        assert row["outcome"] is None


class TestItFailsCleanWithoutPostgres:
    def test_the_listing_still_answers_on_duckdb(self, seeded_app_both):
        """`session_facets` cannot be read on the frozen DuckDB app-state
        backend. The page is not a PG-only feature, so it must degrade — 200
        with the column declared unavailable, never a 501 and never a 500."""
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("this is the DuckDB half of the contract")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-5/plain.jsonl", "plain-id")

        body = _body(c, token)
        assert body["outcomes"] == {
            "available": False,
            "reason": "requires_postgres",
            "extraction_enabled": False,
        }
        assert next(r for r in body["rows"] if r["session_file"] == "u-5/plain.jsonl")["outcome"] is None

    def test_an_outcome_filter_is_refused_rather_than_silently_ignored(self, seeded_app_both):
        """Answering 200 with an unfiltered list would be a lie about what the
        rows are — the caller asked for failures and got everything."""
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("this is the DuckDB half of the contract")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list",
            headers=_h(token),
            params={"since_minutes": 600, "outcome": "failed"},
        )
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"

    def test_the_response_says_whether_extraction_is_on(self, seeded_app_both):
        """Stored outcomes stay readable with the feature off, but they stop
        updating — the page has to be able to say so."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("reads the store, which is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("u-6/any.jsonl", "any-id")

        outcomes = _body(c, token)["outcomes"]
        assert outcomes["available"] is True
        # Off by default in tests; the flag mirrors `session_analysis.enabled`.
        assert outcomes["extraction_enabled"] is False


class TestFilteringByOutcome:
    def _seed_three(self) -> None:
        _seed_session("f-1/good.jsonl", "good-id")
        _seed_facet("analyst", "good-id", succeeded=True, category="analysis")
        _seed_session("f-2/bad.jsonl", "bad-id")
        _seed_facet("analyst", "bad-id", succeeded=False, failure_type="wrong_answer", category="debugging")
        _seed_session("f-3/unknown.jsonl", "unknown-id")

    def test_failed_selects_only_the_failed_session(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        self._seed_three()

        files = {r["session_file"] for r in _rows(c, token, outcome="failed")}
        assert files == {"f-2/bad.jsonl"}

    def test_succeeded_excludes_the_unanalyzed_one(self, seeded_app_both):
        """Unknown is a third state, not a quiet success."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        self._seed_three()

        files = {r["session_file"] for r in _rows(c, token, outcome="succeeded")}
        assert files == {"f-1/good.jsonl"}

    def test_unanalyzed_is_selectable_in_its_own_right(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        self._seed_three()

        files = {r["session_file"] for r in _rows(c, token, outcome="unknown")}
        assert files == {"f-3/unknown.jsonl"}

    def test_category_narrows_to_that_kind_of_work(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        self._seed_three()

        files = {r["session_file"] for r in _rows(c, token, category="debugging")}
        assert files == {"f-2/bad.jsonl"}

    def test_the_kpis_honour_the_same_filter(self, seeded_app_both):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        self._seed_three()

        k = c.get(
            "/api/admin/sessions/kpis",
            headers=_h(token),
            params={"since_minutes": 600, "outcome": "failed"},
        ).json()
        assert k["sessions_total"] == 1

    def test_an_unknown_outcome_value_is_refused(self, seeded_app_both):
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list",
            headers=_h(token),
            params={"since_minutes": 600, "outcome": "probably-fine"},
        )
        assert resp.status_code == 422, resp.text


class TestTheVerdictFilterIsAJoin:
    """Review of #2679. Resolving the filter to an id list first lost three
    things; the EXISTS join gets each of them back. Every case here failed
    against the id-list implementation."""

    def test_two_corpora_sharing_one_id_keep_their_own_verdicts(self, seeded_app_both):
        """A facet's identity is `(source, thread_id)` precisely because a
        chat id and an analyst id may coincide. An id list drops the corpus,
        and one verdict then speaks for both sessions."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        # Same id, different corpora: the chat one succeeded, the CLI one failed.
        _seed_session("u-a/chat-dupe.jsonl", "dupe")
        _seed_facet("chat", "dupe", succeeded=True, label="the chat one")
        _seed_session("u-b/dupe.jsonl", "dupe")
        _seed_facet("analyst", "dupe", succeeded=False, failure_type="tool_error", label="the laptop one")

        failed = {r["session_file"] for r in _rows(c, token, outcome="failed")}
        assert failed == {"u-b/dupe.jsonl"}
        succeeded = {r["session_file"] for r in _rows(c, token, outcome="succeeded")}
        assert succeeded == {"u-a/chat-dupe.jsonl"}

    def test_a_late_upload_keeps_its_verdict(self, seeded_app_both):
        """The listing windows on ARRIVAL by default; a facet has no arrival
        clock. Pre-windowing verdicts by `conversation_start` dropped a
        month-old conversation uploaded today out of its own filter."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        from src.repositories import session_facets_repo, usage_repo

        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        now = datetime.now(UTC)
        old = now - timedelta(days=30)
        usage_repo().upsert_summary(
            {
                "session_file": "u-late/old-session.jsonl",
                "session_id": "old-session",
                "username": "late@example.com",
                "started_at": old,
                "ended_at": old,
                "uploaded_at": now,  # arrived today
                "active_seconds": 60,
                "tool_calls": 1,
                "tool_errors": 0,
                "primary_model": "claude-sonnet-4-6",
                "input_tokens": 10,
            },
            processor_version=2,
        )
        session_facets_repo().upsert(
            {
                "source": "analyst",
                "thread_id": "old-session",
                "conversation_start": old,
                "conversation_end": old,
                "extracted_at": old,
                "model": "claude-haiku-4-5",
                "prompt_version": 1,
                "task_succeeded": False,
                "failure_type": "wrong_answer",
                "task_category": "analysis",
            }
        )

        # It is in the default (arrival-anchored) 24h listing…
        assert "u-late/old-session.jsonl" in {r["session_file"] for r in _rows(c, token, since_minutes=1440)}
        # …so its month-old verdict has to travel with it.
        assert "u-late/old-session.jsonl" in {
            r["session_file"] for r in _rows(c, token, since_minutes=1440, outcome="failed")
        }
        assert "u-late/old-session.jsonl" not in {
            r["session_file"] for r in _rows(c, token, since_minutes=1440, outcome="unknown")
        }

    def test_a_narrow_filter_is_never_refused_for_someone_elses_volume(self, seeded_app_both):
        """The cap counted every matching verdict in the window, so one
        user's single failure was refused because thousands of other
        conversations also failed. There is no id list to cap now."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        for i in range(30):
            _seed_session(f"noise/{i}.jsonl", f"noise-{i}", username="someone@example.com")
            _seed_facet("analyst", f"noise-{i}", succeeded=False, failure_type="tool_error")
        _seed_session("mine/one.jsonl", "mine-one", username="alice@example.com")
        _seed_facet("analyst", "mine-one", succeeded=False, failure_type="wrong_answer")

        rows = _rows(c, token, outcome="failed", username="alice@example.com")
        assert [r["session_file"] for r in rows] == ["mine/one.jsonl"]

    def test_unknown_and_a_category_select_nothing(self, seeded_app_both):
        """"Nobody analyzed it" and "its analyzed category is X" have an
        empty intersection — the category lives on the row whose absence
        `unknown` asserts."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("mix/analyzed.jsonl", "analyzed", username="x@example.com")
        _seed_facet("analyst", "analyzed", category="analysis")
        _seed_session("mix/other.jsonl", "other-cat", username="x@example.com")
        _seed_facet("analyst", "other-cat", category="debugging")
        _seed_session("mix/none.jsonl", "unanalyzed-one", username="x@example.com")

        assert _rows(c, token, outcome="unknown", category="analysis") == []


class TestAnUnreadableVerdictStoreIsDeclared:
    """Review of #2679. The batch verdict read is wrapped so a failing store
    cannot take the listing down — but `outcome: null` on every row is the
    exact shape of "nobody has analyzed this conversation". Serving that
    silently turns an outage into a measurement."""

    def test_a_failed_read_hides_the_column_instead_of_dashing_it(self, seeded_app_both, monkeypatch):
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("boom/one.jsonl", "boom-one")
        _seed_facet("analyst", "boom-one", succeeded=True)

        import app.api.admin_sessions as mod

        real = mod.session_facets_repo

        class Broken:
            def __getattr__(self, name):
                return getattr(real(), name)

            def outcomes_for(self, keys):
                raise RuntimeError("verdict store is down")

        monkeypatch.setattr(mod, "session_facets_repo", lambda: Broken())

        body = c.get("/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440}).json()

        # The rows still answer — everything but the verdict is still true.
        assert "boom/one.jsonl" in {r["session_file"] for r in body["rows"]}
        # …and the page is told not to draw a column it could not read.
        assert body["outcomes"]["available"] is False
        assert body["outcomes"]["reason"] == "read_failed"

    def test_a_readable_store_stays_available(self, seeded_app_both):
        """The failure path must not be the only path that sets a reason."""
        if seeded_app_both["backend"] != "pg":
            pytest.skip("session_facets is Postgres-only")
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        _seed_session("fine/one.jsonl", "fine-one")
        body = c.get("/api/admin/sessions/list", headers=_h(token), params={"since_minutes": 1440}).json()
        assert body["outcomes"]["available"] is True
        assert body["outcomes"]["reason"] is None
