"""`/api/admin/sessions/*` — tokens, cost and the surface (chat vs CLI) facet.

Stage 1 of #2649. Every number here is derived from counters the summary row
already stored; nothing new is measured. What the tests pin is that the
derivation is honest:

- cost is priced per ROW's own model through ``src.llm_pricing`` — the one
  place token counts become USD — never by pricing a cross-model token sum at
  a single model's rate;
- a row whose counters are all absent/zero prices to ``None``, not ``$0.00``:
  the UsageProcessor not having run is not the same measurement as a session
  that spent nothing (the transcript viewer draws the same distinction);
- the surface filter keys on the exported chat file's ``chat-`` basename
  prefix, which is the only thing that distinguishes an exported web-chat
  session from a Claude Code one in this table.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_session(
    conn,
    session_file: str,
    username: str = "alice@example.com",
    *,
    session_id: str | None = None,
    model: str = "claude-sonnet-4-6",
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_creation_tokens: int = 0,
) -> None:
    conn.execute(
        """
        INSERT INTO usage_session_summary
          (session_file, session_id, username, started_at, ended_at,
           active_seconds, wall_seconds, user_messages, assistant_messages,
           tool_calls, tool_errors, skill_invocations, subagent_dispatches,
           mcp_calls, slash_commands, distinct_tools, distinct_skills,
           primary_model, input_tokens, output_tokens, cache_read_tokens,
           cache_creation_tokens, processor_version)
        VALUES (?, ?, ?, current_timestamp, current_timestamp,
                10, 30, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, ?, ?, ?, ?, ?, 2)
        """,
        [
            session_file,
            # Default: the filename's own stem, which is what an uploaded
            # Claude Code transcript carries. A chat export passes the chat
            # id explicitly — the exporter names the file after it, and that
            # pairing IS the provenance test the surface filter applies.
            session_id or session_file.rsplit("/", 1)[-1].removesuffix(".jsonl"),
            username,
            model,
            input_tokens,
            output_tokens,
            cache_read_tokens,
            cache_creation_tokens,
        ],
    )


def _rows(client, token, **params) -> list[dict]:
    resp = client.get(
        "/api/admin/sessions/list",
        headers=_auth(token),
        params={"since_minutes": 60, **params},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


class TestCostAndTokensOnTheListing:
    def test_row_carries_total_tokens_and_cost_priced_on_its_own_model(self, seeded_app):
        from src.db import get_system_db
        from src.llm_pricing import aggregate_cost_usd

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(
                conn,
                "dir-a/priced.jsonl",
                model="claude-sonnet-4-6",
                input_tokens=1_000,
                output_tokens=2_000,
                cache_read_tokens=3_000,
                cache_creation_tokens=4_000,
            )
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "dir-a/priced.jsonl")
        assert row["total_tokens"] == 1_000 + 2_000 + 3_000 + 4_000
        assert row["cost_usd"] == pytest.approx(
            aggregate_cost_usd(
                model="claude-sonnet-4-6",
                input_tokens=1_000,
                output_tokens=2_000,
                cache_read_tokens=3_000,
                cache_creation_tokens=4_000,
            )
        )
        # Cache reads are a tenth of input and cache writes a multiple of it —
        # a cost that ignored the cache split would land on a different number.
        assert row["cost_usd"] != aggregate_cost_usd(model="claude-sonnet-4-6", input_tokens=10_000)

    def test_a_row_with_no_counters_prices_to_none_not_zero(self, seeded_app):
        """The UsageProcessor not having recorded usage is not a measurement
        of zero spend. The UI renders `None` as an em dash."""
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "dir-b/unpriced.jsonl")
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "dir-b/unpriced.jsonl")
        assert row["total_tokens"] is None
        assert row["cost_usd"] is None

    def test_sort_by_total_tokens_orders_on_the_summed_counters(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            # The big row is big only in CACHE, so a sort that summed input +
            # output alone would put them the other way round.
            _seed_session(conn, "dir-c/big.jsonl", input_tokens=1, cache_read_tokens=99_000)
            _seed_session(conn, "dir-c/small.jsonl", input_tokens=500, output_tokens=500)
        finally:
            conn.close()

        files = [r["session_file"] for r in _rows(c, token, sort="total_tokens:desc")]
        assert files.index("dir-c/big.jsonl") < files.index("dir-c/small.jsonl")


class TestCostKpi:
    def test_totals_price_each_model_separately(self, seeded_app):
        """Two models, two price tiers. The total must be the sum of each
        model's own priced usage — pricing the pooled token count at one
        model's rate is the failure this pins."""
        from src.db import get_system_db
        from src.llm_pricing import aggregate_cost_usd

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "k/opus.jsonl", model="claude-opus-5", input_tokens=10_000)
            _seed_session(conn, "k/haiku.jsonl", model="claude-haiku-4-5", input_tokens=10_000)
        finally:
            conn.close()

        resp = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()

        expected = aggregate_cost_usd(model="claude-opus-5", input_tokens=10_000) + aggregate_cost_usd(
            model="claude-haiku-4-5", input_tokens=10_000
        )
        assert data["tokens_total"] == 20_000
        assert data["cost_usd_total"] == pytest.approx(expected)
        # Both tiers are distinct, so a single-rate total cannot coincide.
        assert data["cost_usd_total"] != pytest.approx(
            aggregate_cost_usd(model="claude-haiku-4-5", input_tokens=20_000)
        )

    def test_empty_window_reports_zero_not_null(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        resp = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 1},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["cost_usd_total"] == 0.0
        assert resp.json()["tokens_total"] == 0


class TestSurfaceFilter:
    """Exported web-chat sessions are `<user_id>/chat-<chat_id>.jsonl`
    (`app/chat/session_export.py`); everything else came off a laptop."""

    def _seed_both(self, conn) -> None:
        _seed_session(conn, "u-1/chat-abc123.jsonl", session_id="abc123", input_tokens=10)
        _seed_session(conn, "u-1/1a2b3c4d-cli.jsonl", input_tokens=10)

    def test_source_chat_keeps_only_exported_chat_files(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_both(conn)
        finally:
            conn.close()

        files = [r["session_file"] for r in _rows(c, token, source="chat")]
        assert "u-1/chat-abc123.jsonl" in files
        assert "u-1/1a2b3c4d-cli.jsonl" not in files

    def test_source_cli_is_the_exact_complement(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_both(conn)
        finally:
            conn.close()

        files = [r["session_file"] for r in _rows(c, token, source="cli")]
        assert "u-1/1a2b3c4d-cli.jsonl" in files
        assert "u-1/chat-abc123.jsonl" not in files

    def test_a_cli_file_merely_containing_chat_is_not_a_chat_session(self, seeded_app):
        """The prefix is anchored at the BASENAME — a session whose id happens
        to contain `chat-` is still a Claude Code session."""
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "u-2/deadbeef-chat-notes.jsonl", input_tokens=10)
        finally:
            conn.close()

        assert "u-2/deadbeef-chat-notes.jsonl" not in [r["session_file"] for r in _rows(c, token, source="chat")]
        assert "u-2/deadbeef-chat-notes.jsonl" in [r["session_file"] for r in _rows(c, token, source="cli")]

    def test_an_unknown_source_is_refused(self, seeded_app):
        c, token = seeded_app["client"], seeded_app["admin_token"]
        resp = c.get(
            "/api/admin/sessions/list",
            headers=_auth(token),
            params={"since_minutes": 60, "source": "telegram"},
        )
        assert resp.status_code == 422, resp.text

    def test_kpis_honour_the_same_filter(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_both(conn)
        finally:
            conn.close()

        chat = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60, "source": "chat"},
        ).json()
        assert chat["sessions_total"] == 1

    def test_facets_expose_the_sources_with_counts(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_both(conn)
            _seed_session(conn, "u-3/another-cli.jsonl")
        finally:
            conn.close()

        resp = c.get(
            "/api/admin/sessions/facets",
            headers=_auth(token),
            params={"since_minutes": 60},
        )
        assert resp.status_code == 200, resp.text
        sources = {s["value"]: s["count"] for s in resp.json()["sources"]}
        assert sources["chat"] == 1
        assert sources["cli"] == 2


class TestCostCoverage:
    """PR #2653 review: the rows call an all-zero session unmeasured, so the
    KPI must not quietly present the same window as a complete bill."""

    def test_a_window_with_nothing_measured_reports_null_not_zero(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "cov/a.jsonl")
            _seed_session(conn, "cov/b.jsonl")
        finally:
            conn.close()

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert d["cost_usd_total"] is None
        assert d["session_coverage"] == "none"
        assert (d["measured_sessions"], d["unmeasured_sessions"]) == (0, 2)

    def test_a_partly_measured_window_says_so_and_bills_the_measured_part(self, seeded_app):
        from src.db import get_system_db
        from src.llm_pricing import aggregate_cost_usd

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "cov/measured.jsonl", model="claude-haiku-4-5", input_tokens=10_000)
            _seed_session(conn, "cov/blank.jsonl")
        finally:
            conn.close()

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert d["cost_usd_total"] == pytest.approx(aggregate_cost_usd(model="claude-haiku-4-5", input_tokens=10_000))
        assert d["session_coverage"] == "partial"
        assert (d["measured_sessions"], d["unmeasured_sessions"]) == (1, 1)

    def test_a_fully_measured_window_is_complete(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "cov/one.jsonl", input_tokens=5)
        finally:
            conn.close()

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert d["session_coverage"] == "complete"
        assert d["unmeasured_sessions"] == 0

    def test_an_empty_window_is_complete_at_zero(self, seeded_app):
        """Nothing to measure is not the same as something unmeasured."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 1},
        ).json()
        assert d["cost_usd_total"] == 0.0
        assert d["session_coverage"] == "complete"

    def test_both_surfaces_name_the_rate_basis(self, seeded_app):
        """A summary row pools every model's tokens and keeps one
        `primary_model`, so a session that switched models is charged at one
        rate. Say so rather than letting the figure pass as exact."""
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "basis/one.jsonl", input_tokens=100)
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "basis/one.jsonl")
        assert row["cost_basis"] == "primary_model"
        kpis = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert kpis["cost_basis"] == "primary_model"


class TestFacetsFollowTheListingWindow:
    """PR #2653 review: the listing windows on ARRIVAL by default, so a facet
    computed on `started_at` can omit a value whose sessions are on screen."""

    def _seed_late_upload(self, conn) -> None:
        conn.execute(
            """
            INSERT INTO usage_session_summary
              (session_file, session_id, username, started_at, ended_at, uploaded_at,
               active_seconds, wall_seconds, user_messages, assistant_messages,
               tool_calls, tool_errors, skill_invocations, subagent_dispatches,
               mcp_calls, slash_commands, distinct_tools, distinct_skills,
               primary_model, input_tokens, output_tokens, cache_read_tokens,
               cache_creation_tokens, processor_version)
            VALUES ('u-9/chat-late.jsonl', 'late', 'late@example.com',
                    current_timestamp - INTERVAL 30 DAY,
                    current_timestamp - INTERVAL 30 DAY,
                    current_timestamp,
                    10, 30, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0, 'claude-sonnet-4-6', 1, 1, 0, 0, 2)
            """
        )

    def test_a_late_upload_keeps_its_surface_in_the_dropdown(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_late_upload(conn)
        finally:
            conn.close()

        # It is IN the listing for a 24h window (arrival anchor, the default)…
        files = [r["session_file"] for r in _rows(c, token, since_minutes=1440)]
        assert "u-9/chat-late.jsonl" in files

        # …so the surface it belongs to has to be offerable for that window.
        facets = c.get(
            "/api/admin/sessions/facets",
            headers=_auth(token),
            params={"since_minutes": 1440},
        ).json()
        assert "chat" in {s["value"] for s in facets["sources"]}
        assert "late@example.com" in {u["value"] for u in facets["users"]}

    def test_the_started_anchor_still_windows_on_the_session_itself(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            self._seed_late_upload(conn)
        finally:
            conn.close()

        facets = c.get(
            "/api/admin/sessions/facets",
            headers=_auth(token),
            params={"since_minutes": 1440, "anchor": "started"},
        ).json()
        assert "late@example.com" not in {u["value"] for u in facets["users"]}


class TestCacheAccountingIsNotClaimed:
    """PR #2653 review: `usage_session_summary`'s cache columns are NOT NULL
    with a 0 default, and `compute_summary` writes 0 for a transcript that
    carries no `cache_*` keys at all — a chat exported from the DuckDB
    backend, or any session older than prompt caching. The chat export goes
    out of its way to keep "unknown" distinct from "measured zero"
    (`app/chat/session_export.py`), and this table loses that distinction.
    So the response must not imply the cache half was accounted for.
    """

    def test_a_cache_blind_session_is_counted_measured_but_not_certified(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            # Input + output only: indistinguishable here from a session that
            # genuinely cached nothing.
            _seed_session(conn, "cb/precache.jsonl", input_tokens=9_000, output_tokens=1_000)
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "cb/precache.jsonl")
        assert row["cache_accounting"] == "unknown"

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        # The session IS measured — it has usage — so coverage is complete…
        assert d["session_coverage"] == "complete"
        assert d["measured_sessions"] == 1
        # …but nothing here claims its cache tokens were accounted for, which
        # is a different question and one this table cannot answer.
        assert d["cache_accounting"] == "unknown"

    def test_the_coverage_field_is_named_for_what_it_counts(self, seeded_app):
        """It certifies SESSIONS (every one has usage recorded), never that
        each one's four counters are complete."""
        c, token = seeded_app["client"], seeded_app["admin_token"]
        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 1},
        ).json()
        assert "session_coverage" in d
        assert "cost_coverage" not in d


class TestUnknownModelsAreNotAssertedSpend:
    """PR #2653 review: `cost_usd` falls back to `DEFAULT_PRICE` — the most
    expensive general-purpose tier — when a model is missing or unrecognized.
    That fallback is a SPEND-CAP guardrail ("guess in the direction that stops
    sooner"); reported as-is on a cost surface it overstates a cheap session.
    `src.llm_pricing.resolve_price_key` exists to say which of the two
    happened, and these pin that it is actually said.
    """

    def test_a_recognized_model_names_the_price_key_it_used(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "pk/known.jsonl", model="claude-sonnet-4-6", input_tokens=1_000)
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "pk/known.jsonl")
        assert row["priced_as"] == "claude-sonnet-4-6"
        assert row["cost_basis"] == "primary_model"

    def test_an_unknown_model_is_flagged_as_the_fallback_rate(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "pk/mystery.jsonl", model="some-vendor-alias-v9", input_tokens=1_000)
        finally:
            conn.close()

        row = next(r for r in _rows(c, token) if r["session_file"] == "pk/mystery.jsonl")
        assert row["priced_as"] is None
        assert row["cost_basis"] == "default_rate"

    def test_the_window_counts_how_many_sessions_it_had_to_guess_at(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "pk/w-known.jsonl", model="claude-haiku-4-5", input_tokens=1_000)
            _seed_session(conn, "pk/w-mystery.jsonl", model="some-vendor-alias-v9", input_tokens=1_000)
            # An UNMEASURED session with an unknown model contributes no cost,
            # so it must not inflate the caveat either.
            _seed_session(conn, "pk/w-blank.jsonl", model="another-alias")
        finally:
            conn.close()

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert d["default_priced_sessions"] == 1

    def test_a_window_with_no_guesses_says_zero(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "pk/clean.jsonl", model="claude-opus-5", input_tokens=1_000)
        finally:
            conn.close()

        d = c.get(
            "/api/admin/sessions/kpis",
            headers=_auth(token),
            params={"since_minutes": 60},
        ).json()
        assert d["default_priced_sessions"] == 0


class TestTheWindowSaysWhenItGuessed:
    """PR #2653 review: the KPI reported a constant `cost_basis` while rows
    vary it, so a window containing fallback-priced sessions still claimed
    every token was charged at a session's own model."""

    def test_a_window_with_one_guess_reports_mixed(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "mx/known.jsonl", model="claude-opus-5", input_tokens=1_000)
            _seed_session(conn, "mx/alias.jsonl", model="vendor-alias-x", input_tokens=1_000)
        finally:
            conn.close()

        d = c.get("/api/admin/sessions/kpis", headers=_auth(token), params={"since_minutes": 60}).json()
        assert d["cost_basis"] == "mixed"
        assert d["default_priced_sessions"] == 1

    def test_all_recognized_reports_primary_model(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "mx/only-known.jsonl", model="claude-haiku-4-5", input_tokens=1_000)
        finally:
            conn.close()

        d = c.get("/api/admin/sessions/kpis", headers=_auth(token), params={"since_minutes": 60}).json()
        assert d["cost_basis"] == "primary_model"

    def test_all_guessed_reports_default_rate(self, seeded_app):
        from src.db import get_system_db

        c, token = seeded_app["client"], seeded_app["admin_token"]
        conn = get_system_db()
        try:
            _seed_session(conn, "mx/alias-a.jsonl", model="vendor-alias-a", input_tokens=1_000)
            _seed_session(conn, "mx/alias-b.jsonl", model=None, input_tokens=1_000)
        finally:
            conn.close()

        d = c.get("/api/admin/sessions/kpis", headers=_auth(token), params={"since_minutes": 60}).json()
        assert d["cost_basis"] == "default_rate"
        assert d["default_priced_sessions"] == 2


class TestThePageSurvivesAHostileUrl:
    """PR #2653 review: an unsupported `?source=` reached the API verbatim,
    which answers 422 — and every loader swallows its error, so the page sat
    on "Loading…" forever. The page filters the value, and a request that
    fails anyway says so instead of pretending to still be working."""

    def test_the_server_still_refuses_a_bad_source(self, seeded_app):
        """The client filter is a courtesy; the API stays the boundary."""
        resp = seeded_app["client"].get(
            "/api/admin/sessions/list",
            headers=_auth(seeded_app["admin_token"]),
            params={"since_minutes": 60, "source": "../etc"},
        )
        assert resp.status_code == 422


class TestTheWindowsTrend:
    """Stage 3 of #2649 — "is this getting worse?" needs a shape, not a
    single total. The series rides on the KPI response so the page draws
    both from one read of one window."""

    def _kpis(self, seeded_app, **params) -> dict:
        resp = seeded_app["client"].get(
            "/api/admin/sessions/kpis",
            headers=_auth(seeded_app["admin_token"]),
            params={"since_minutes": 60, **params},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_the_bucket_matches_the_window_length(self, seeded_app):
        """A day bucketed by day is one point; a year by day is 365 in 90px."""
        assert self._kpis(seeded_app, since_minutes=60)["trend"]["bucket"] == "hour"
        assert self._kpis(seeded_app, since_minutes=60 * 24 * 7)["trend"]["bucket"] == "day"
        assert self._kpis(seeded_app, since_minutes=525_600)["trend"]["bucket"] == "week"

    def test_a_point_prices_each_model_on_its_own_rates(self, seeded_app):
        from src.db import get_system_db
        from src.llm_pricing import aggregate_cost_usd

        conn = get_system_db()
        try:
            _seed_session(conn, "tr/opus.jsonl", model="claude-opus-5", input_tokens=10_000)
            _seed_session(conn, "tr/haiku.jsonl", model="claude-haiku-4-5", input_tokens=10_000)
        finally:
            conn.close()

        points = self._kpis(seeded_app)["trend"]["points"]
        # The window materializes every bucket, so find the one the seeded
        # sessions landed in rather than assuming it is the only one.
        populated = [p for p in points if p["sessions"]]
        assert len(populated) == 1, points
        expected = aggregate_cost_usd(model="claude-opus-5", input_tokens=10_000) + aggregate_cost_usd(
            model="claude-haiku-4-5", input_tokens=10_000
        )
        assert populated[0]["sessions"] == 2
        assert populated[0]["cost_usd"] == pytest.approx(expected)
        assert populated[0]["tokens"] == 20_000

    def test_the_trend_totals_agree_with_the_headline(self, seeded_app):
        """A sparkline that sums to something other than the number above it
        is worse than no sparkline."""
        from src.db import get_system_db

        conn = get_system_db()
        try:
            _seed_session(conn, "tr/a.jsonl", input_tokens=500)
            _seed_session(conn, "tr/b.jsonl", input_tokens=700)
        finally:
            conn.close()

        d = self._kpis(seeded_app)
        assert sum(p["sessions"] for p in d["trend"]["points"]) == d["sessions_total"]
        assert sum(p["tokens"] for p in d["trend"]["points"]) == d["tokens_total"]

    def test_percentiles_describe_the_spread_and_stay_null_when_empty(self, seeded_app):
        from src.db import get_system_db

        conn = get_system_db()
        try:
            for i in range(5):
                _seed_session(conn, f"pc/{i}.jsonl", input_tokens=10)
        finally:
            conn.close()

        d = self._kpis(seeded_app)
        assert d["duration_seconds"]["p50"] == 10  # the fixture's active_seconds
        empty = self._kpis(seeded_app, since_minutes=1, username="nobody@example.com")
        assert empty["duration_seconds"] == {"p50": None, "p95": None}

    def test_failing_tools_are_scoped_to_the_filter(self, seeded_app):
        """The panel sits beside a filtered table; ranking the whole window
        there would describe a different population than the rows on screen."""
        from src.db import get_system_db

        conn = get_system_db()
        try:
            _seed_session(conn, "ftw/mine.jsonl", username="mine@example.com", input_tokens=10)
            conn.execute(
                """INSERT INTO usage_events
                   (id, session_id, session_file, username, event_type, tool_name,
                    is_error, source, occurred_at, processor_version)
                   VALUES ('ev1', 'mine', 'ftw/mine.jsonl', 'mine@example.com',
                           'tool_use', 'Bash', TRUE, 'jsonl', current_timestamp, 2)"""
            )
        finally:
            conn.close()

        mine = self._kpis(seeded_app, username="mine@example.com")["failing_tools"]
        assert mine and mine[0]["tool_name"] == "Bash" and mine[0]["errors"] == 1
        assert mine[0]["rate"] == 1.0
        assert self._kpis(seeded_app, username="someone-else@example.com")["failing_tools"] == []


class TestTheTrendDrawsTheWholeWindow:
    """Review of #2683. SQL returns no row for a quiet period, so the line
    joined non-adjacent points as if they were neighbours: a month with
    activity on the 1st and the 30th drew two points side by side, reading
    as two consecutive periods of steady use. Quiet periods are data — they
    are the shape of the window."""

    def _kpis(self, seeded_app, **params) -> dict:
        resp = seeded_app["client"].get(
            "/api/admin/sessions/kpis",
            headers=_auth(seeded_app["admin_token"]),
            params={"since_minutes": 60 * 24 * 7, **params},
        )
        assert resp.status_code == 200, resp.text
        return resp.json()

    def test_every_period_in_the_window_has_a_point(self, seeded_app):
        from src.db import get_system_db

        conn = get_system_db()
        try:
            _seed_session(conn, "gap/one.jsonl", input_tokens=1_000)
        finally:
            conn.close()

        points = self._kpis(seeded_app)["trend"]["points"]
        # A seven-day window buckets daily: eight edges (today included).
        assert len(points) >= 7, points
        assert sum(1 for p in points if p["sessions"]) == 1

    def test_the_points_are_contiguous_and_in_utc(self, seeded_app):
        """A generated bucket that did not match a queried one would double
        the period instead of filling it."""
        from datetime import datetime, timedelta

        points = self._kpis(seeded_app)["trend"]["points"]
        stamps = [datetime.fromisoformat(p["t"]) for p in points]
        assert all(s.tzinfo is None for s in stamps), "buckets are naive UTC on both backends"
        assert stamps == sorted(stamps)
        for earlier, later in zip(stamps, stamps[1:], strict=False):
            assert later - earlier == timedelta(days=1), (earlier, later)

    def test_a_quiet_period_is_a_real_zero(self, seeded_app):
        points = self._kpis(seeded_app)["trend"]["points"]
        quiet = [p for p in points if not p["sessions"]]
        assert quiet, points
        # No sessions ran, so nothing was spent — that IS a measurement.
        assert all(p["cost_usd"] == 0.0 for p in quiet)
        assert all(p["tokens"] == 0 for p in quiet)

    def test_an_unmeasured_period_is_not_a_zero(self, seeded_app):
        """A bucket whose sessions have no token counters prices to None:
        the headline already withholds an unmeasured window's cost, and a
        sparkline dipping to zero where the processor has not run yet is a
        measurement the data does not support."""
        from src.db import get_system_db

        conn = get_system_db()
        try:
            _seed_session(conn, "unmeasured/one.jsonl")  # no token counters at all
        finally:
            conn.close()

        points = self._kpis(seeded_app)["trend"]["points"]
        populated = [p for p in points if p["sessions"]]
        assert populated, points
        assert populated[0]["measured_sessions"] == 0
        assert populated[0]["cost_usd"] is None


def test_a_split_session_total_is_rounded_once_not_per_model():
    from app.api.admin_sessions import _split_pricing

    part = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 1, "cache_creation_tokens": 0}
    cost, basis, _, models = _split_pricing(
        [{**part, "model": "claude-opus-4-7"}, {**part, "model": "claude-sonnet-4-6"}]
    )

    assert basis == "per_model"
    assert all(m["cost_usd"] == 0 for m in models)
    assert cost == 0.000001


@pytest.mark.parametrize("model", ["mixed", "routed"])
def test_mixed_aggregate_usage_has_no_single_model_price(model):
    from app.api.admin_sessions import _cost_basis_of, _split_pricing, _tokens_and_cost, _trend_points

    counts = {"input_tokens": 1_000_000, "output_tokens": 200, "cache_read_tokens": 0, "cache_creation_tokens": 0}
    assert _tokens_and_cost({**counts, "primary_model": model}) == (1_000_200, None)
    assert _cost_basis_of(model) == "unavailable"
    cost, basis, priced_as, models = _split_pricing(
        [
            {**counts, "model": "claude-haiku-5-5"},
            {**counts, "model": model},
        ]
    )
    assert (cost, basis, priced_as) == (None, "unavailable", None)
    assert models[1]["cost_usd"] is None
    assert models[0]["cost_usd"] > 0
    points = _trend_points([{**counts, "model": model, "bucket": "2026-11-01", "sessions": 1, "measured_sessions": 1}])
    assert points[0]["cost_usd"] is None
