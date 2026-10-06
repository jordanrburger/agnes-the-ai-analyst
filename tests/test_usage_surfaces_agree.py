"""The numbers must agree: every surface that reports one user's token usage
reports the SAME tokens, and the same cost for them.

Four surfaces read ``usage_session_summary`` for "how much did this person
spend": the analyst's own ``/api/me/stats/tokens``, an analyst SELECT over the
internal ``agnes_sessions`` table, the admin adoption drill-down, and the admin
telemetry KPI cards. Before the shared read model
(``app/services/usage_stats.py``) each computed its own aggregate, which is how
``/me/activity`` could render zeros for a user the admin dashboards showed as
the busiest on the instance.

This file is the regression net for that class of bug. It is deliberately
driven by a NON-ADMIN analyst wherever the analyst-facing surface is the
subject — Admin is a god-mode short-circuit on every access check, so an
admin-driven visibility assertion asserts nothing. Reading ``agnes_sessions``
at all now requires the seeded ``agnes-usage`` data package in the caller's
stack (Task 8), so the fixture grants it the way an admin would.

The PG-only half of the contract — per-turn rows, and a chat session whose
cache tokens are recorded live under a bare ``chat-<id>.jsonl`` key — lives in
``tests/db_pg/test_usage_surfaces_agree_pg.py``, where the backend-parametrized
fixtures are.

Plan: ``docs/superpowers/plans/2026-08-31-usage-package-per-turn-tokens.md``
Task 10; design: ``docs/superpowers/specs/2026-08-31-usage-package-and-
per-turn-tokens-design.md`` §4 + §6.
"""

from __future__ import annotations

import pytest

from connectors.internal.registry import (
    USAGE_PACKAGE_SLUG,
    ensure_internal_package_seeded,
    ensure_internal_tables_registered,
)
from src.db import get_system_db
from src.llm_pricing import cost_usd
from src.repositories import data_packages_repo

ANALYST_ID = "analyst1"
ANALYST_EMAIL = "analyst@test.com"
VIEWER_ID = "viewer1"

MODEL = "claude-sonnet-5"

#: (session_file, session_id, username, user_id, in, out, cache_read, cache_creation)
_SESSIONS = [
    (f"{ANALYST_ID}/s1.jsonl", "s-an-1", ANALYST_EMAIL, ANALYST_ID, 100, 200, 300, 40),
    (f"{ANALYST_ID}/s2.jsonl", "s-an-2", ANALYST_EMAIL, ANALYST_ID, 7, 11, 13, 17),
    (f"{VIEWER_ID}/s1.jsonl", "s-vi-1", "viewer@test.com", VIEWER_ID, 1000, 2000, 3000, 4000),
]

#: What every surface must report for the analyst — the sum of their two
#: sessions and nothing of the viewer's.
EXPECTED = {"input": 107, "output": 211, "cache_read": 313, "cache_creation": 57}
EXPECTED_TOTAL = sum(EXPECTED.values())
EXPECTED_COST = cost_usd(
    model=MODEL,
    input_tokens=EXPECTED["input"],
    output_tokens=EXPECTED["output"],
    cache_read_tokens=EXPECTED["cache_read"],
    cache_creation_tokens=EXPECTED["cache_creation"],
)

#: The API rounds USD to the microdollar for transport (a template must not be
#: handed 0.30000000000000004), so comparisons against the raw price are exact
#: only to that place.
USD = 1e-6


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_sessions(conn) -> None:
    """Two analyst sessions + one belonging to somebody else.

    ``started_at`` is an hour ago so every window under test (24h upwards)
    contains all of them; a NULL would drop out of the windowed reads and make
    the comparison vacuous.
    """
    for sf, sid, username, uid, tin, tout, tcr, tcc in _SESSIONS:
        conn.execute(
            "INSERT INTO usage_session_summary "
            "(session_file, session_id, username, user_id, primary_model, started_at, "
            " active_seconds, wall_seconds, user_messages, tool_calls, tool_errors, "
            " input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, "
            " processor_version) "
            "VALUES (?, ?, ?, ?, ?, current_timestamp - INTERVAL 1 HOUR, "
            "        60, 60, 1, 1, 0, ?, ?, ?, ?, 1)",
            [sf, sid, username, uid, MODEL, tin, tout, tcr, tcc],
        )


def _grant_usage_package(conn, user_id: str, *, group_name: str = "usage-agree-testers") -> None:
    """Put the seeded ``agnes-usage`` package in *user_id*'s stack — what an
    admin does at /admin/access, and the precondition for the analyst reading
    ``agnes_sessions`` at all since the tables became stack-gated."""
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    pkg = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    assert pkg is not None, "the agnes-usage package must be seeded first"

    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name(group_name) or groups.create(name=group_name, description="test", created_by="test")
    members = UserGroupMembersRepository(conn)
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    grants = ResourceGrantsRepository(conn)
    if not grants.has_grant([grp["id"]], "data_package", pkg["id"]):
        grants.create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg["id"],
            assigned_by="test",
            requirement="required",
        )


@pytest.fixture
def agree(seeded_app):
    """Seeded app + the boot-time internal seeding replayed + usage rows.

    ``seeded_app``'s TestClient never runs the ASGI lifespan, so the seeding
    ``app/main.py`` performs at boot is replayed explicitly here.
    """
    newly_registered = ensure_internal_tables_registered()
    ensure_internal_package_seeded(newly_registered=newly_registered)
    conn = get_system_db()
    try:
        _seed_sessions(conn)
        _grant_usage_package(conn, ANALYST_ID)
    finally:
        conn.close()
    return seeded_app


# ---------------------------------------------------------------------------
# The four surfaces
# ---------------------------------------------------------------------------


def _me_totals(agree) -> dict:
    resp = agree["client"].get("/api/me/stats/tokens?days=30", headers=_auth(agree["analyst_token"]))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _query_sums(agree) -> dict:
    resp = agree["client"].post(
        "/api/query",
        json={
            "sql": "SELECT SUM(input_tokens), SUM(output_tokens), "
            "SUM(cache_read_tokens), SUM(cache_creation_tokens) FROM agnes_sessions"
        },
        headers=_auth(agree["analyst_token"]),
    )
    assert resp.status_code == 200, resp.text
    row = resp.json()["rows"][0]
    return dict(zip(("input", "output", "cache_read", "cache_creation"), (int(v) for v in row)))


def _adoption_user(agree, window: str = "30d") -> dict:
    resp = agree["client"].get(
        f"/api/admin/adoption/users/{ANALYST_ID}/kpis?window={window}",
        headers=_auth(agree["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _telemetry_kpis(agree, *, since_minutes: int = 43200, username: str | None = ANALYST_EMAIL) -> dict:
    url = f"/api/admin/telemetry/kpis?since_minutes={since_minutes}"
    if username:
        url += f"&username={username}"
    resp = agree["client"].get(url, headers=_auth(agree["admin_token"]))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _adoption_top_users(agree, window: str = "30d") -> list[dict]:
    resp = agree["client"].get(
        f"/api/admin/adoption/top-users?window={window}&limit=100",
        headers=_auth(agree["admin_token"]),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["rows"]


def _admin_page(agree, path: str) -> str:
    resp = agree["client"].get(path, headers=_auth(agree["admin_token"]))
    assert resp.status_code == 200, resp.text
    return resp.text


def test_me_stats_reports_the_seeded_totals(agree):
    """Baseline: the analyst's own view is not zero and is not everybody's."""
    totals = _me_totals(agree)["totals"]
    for key, want in EXPECTED.items():
        assert totals[key] == want, key
    assert totals["total"] == EXPECTED_TOTAL
    assert totals["sessions"] == 2


def test_self_view_and_internal_table_agree(agree):
    """``/api/me/stats`` and ``SELECT ... FROM agnes_sessions`` are two reads of
    the same rows through two different code paths (repo aggregate vs the
    RBAC-scoped CTE wrapper). They must not disagree."""
    totals = _me_totals(agree)["totals"]
    sums = _query_sums(agree)
    for key in EXPECTED:
        assert sums[key] == totals[key], key


def test_admin_slice_agrees_with_the_users_own_view(agree):
    """The admin drill-down for one user reports that user's tokens — the same
    total the user sees, never the instance's."""
    totals = _me_totals(agree)["totals"]
    kpis = _adoption_user(agree)
    assert kpis["tokens"] == totals["total"] == EXPECTED_TOTAL


def test_admin_instance_view_is_the_sum_of_its_slices(agree):
    """Guards the direction the per-user assertion cannot: an endpoint that
    ignored its user filter would pass "slice == own view" only if the slice
    really is a slice."""
    resp = agree["client"].get("/api/admin/adoption/kpis?window=30d", headers=_auth(agree["admin_token"]))
    assert resp.status_code == 200, resp.text
    everyone = sum(sum(row[4:]) for row in _SESSIONS)
    assert resp.json()["tokens"] == everyone
    assert everyone > EXPECTED_TOTAL


# ---------------------------------------------------------------------------
# Cost — the same tokens, priced once
# ---------------------------------------------------------------------------


def test_cost_is_the_price_of_the_reported_tokens(agree):
    body = _me_totals(agree)
    assert body["totals"]["cost_usd"] == pytest.approx(EXPECTED_COST, abs=USD)


def test_the_total_says_whether_every_model_could_be_priced(agree):
    assert _me_totals(agree)["totals"]["cost_complete"] is True


def test_cost_column_is_present_per_model(agree):
    body = _me_totals(agree)
    rows = {m["model"]: m for m in body["by_model"]}
    assert set(rows) == {MODEL}
    assert rows[MODEL]["cost_usd"] == pytest.approx(EXPECTED_COST, abs=USD)
    # The column adds up to the headline figure — a per-row cost that does not
    # sum to the total shown above it is the bug this asserts against.
    assert sum(m["cost_usd"] for m in body["by_model"]) == pytest.approx(body["totals"]["cost_usd"], rel=1e-9)


def test_every_surface_prices_the_user_identically(agree):
    """The point of the shared read model: one cost per (user, window), no
    matter which dashboard asks."""
    me = _me_totals(agree)["totals"]["cost_usd"]
    adoption = _adoption_user(agree)["cost_usd"]
    telemetry = _telemetry_kpis(agree)["cost_usd"]
    assert me == pytest.approx(EXPECTED_COST, abs=USD)
    assert adoption == pytest.approx(me, abs=USD)
    assert telemetry == pytest.approx(me, abs=USD)


def test_unfiltered_telemetry_cost_covers_the_instance(agree):
    """Without a username filter the KPI card prices the whole instance, so it
    must be strictly more than one analyst's slice (or unavailable — the
    instance-wide breakdown needs the Postgres-only per-turn table)."""
    body = _telemetry_kpis(agree, username=None)
    assert "cost_usd" in body
    if body["cost_usd"] is not None:
        assert body["cost_usd"] > EXPECTED_COST


def test_existing_kpi_keys_are_untouched(agree):
    """Cost is an ADDITION. Every key the dashboards already read must survive
    — this is what makes the wiring mechanical rather than a rewrite."""
    telemetry = _telemetry_kpis(agree)
    assert {
        "window_minutes",
        "events_total",
        "distinct_users",
        "distinct_tools",
        "errors",
        "error_rate",
    } <= set(telemetry)

    adoption = _adoption_user(agree)
    assert {
        "window",
        "user_id",
        "username",
        "email",
        "active_hours",
        "wall_hours",
        "sessions",
        "prompts",
        "tokens",
        "tool_calls",
        "tool_errors",
        "models",
    } <= set(adoption)

    tokens = _me_totals(agree)
    assert {"days", "daily", "by_model", "top_sessions", "totals"} == set(tokens)
    assert {"input", "output", "cache_read", "cache_creation", "total", "sessions"} <= set(tokens["totals"])


# ---------------------------------------------------------------------------
# The page itself — a cost the API computes but the dashboard never renders is
# not a feature.
# ---------------------------------------------------------------------------


def _activity_page(agree, token: str) -> str:
    resp = agree["client"].get("/me/activity", headers=_auth(token))
    assert resp.status_code == 200, resp.text
    return resp.text


def test_activity_page_renders_a_cost_column(agree):
    html = _activity_page(agree, agree["analyst_token"])
    assert "data-tok-cost" in html  # the headline figure on the By-model card
    assert html.count(">Cost</th>") >= 1


def test_empty_state_says_nothing_was_uploaded_here(agree):
    """A user with no sessions gets an explanation, not a blank tab. The
    wording matters: "zero tokens" reads as a broken dashboard, while "nothing
    was uploaded to THIS server" points at the actual cause (a workspace
    pushing somewhere else)."""
    html = _activity_page(agree, agree["km_admin_token"])
    assert "No sessions have been uploaded to this server yet." in html


def test_empty_state_names_the_last_upload_when_there_was_one(agree):
    """Uploaded but not yet processed is a different story from never uploaded,
    and the audit trail is the only place that knows which one it is."""
    from src.repositories import audit_repo

    audit_repo().log(
        user_id="km_admin1",
        action="session.upload",
        params={"filename": "s.jsonl"},
        result="success",
    )
    html = _activity_page(agree, agree["km_admin_token"])
    assert "No sessions have been uploaded to this server yet." not in html
    assert "most recent" in html and "upload" in html
    assert "UTC" in html


# ---------------------------------------------------------------------------
# Cost has to be VISIBLE, not merely computed. Every surface below returned a
# correct `cost_usd` while its page rendered only token counts, so an admin
# asking "what is this costing us?" had nowhere to look — the figure existed
# and no dashboard showed it.
# ---------------------------------------------------------------------------


def test_adoption_leaderboard_prices_the_user_like_the_drill_down(agree):
    """The leaderboard row and the drill-down are the same user in the same
    window, so they must report the same cost — the row's figure is not a
    second, independently-derived number."""
    rows = _adoption_top_users(agree)
    mine = [r for r in rows if r.get("user_id") == ANALYST_ID]
    assert mine, f"analyst not in the leaderboard: {[r.get('user_id') for r in rows]}"
    assert mine[0]["cost_usd"] == pytest.approx(_adoption_user(agree)["cost_usd"], abs=USD)


def test_the_two_cost_surfaces_price_the_same_sessions(agree):
    """The leaderboard's cost and the drill-down's cost must read the same
    POPULATION, not merely use the same arithmetic.

    The leaderboard prices a whole page in one bulk read; the drill-down still
    calls the per-user path. Those are two different SQL aggregates, and an
    earlier revision gave the bulk one `REAL_SESSION_PREDICATE` — which drops
    an EMPTY `<synthetic>` placeholder (synthetic, no tool calls, no active
    time). None of the four summary reads the per-user pricing path uses
    applies it; the predicate belongs to the ADOPTION reads, which count
    activity rather than spend. So a token-bearing placeholder was priced on
    one surface and not the other, and the same user showed two different
    costs in the same window (Devin Review on #2520).

    Seeds exactly that row — the analyst's two real sessions still make them
    appear on the leaderboard at all, since `adoption_top_users` does apply
    the predicate to pick its ROWS.
    """
    conn = get_system_db()
    try:
        conn.execute(
            "INSERT INTO usage_session_summary "
            "(session_file, session_id, username, user_id, primary_model, started_at, "
            " active_seconds, wall_seconds, user_messages, tool_calls, tool_errors, "
            " input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, "
            " processor_version) "
            "VALUES (?, ?, ?, ?, ?, current_timestamp - INTERVAL 1 HOUR, "
            "        0, 0, 0, 0, 0, ?, 0, 0, 0, 1)",
            [f"{ANALYST_ID}/syn-empty.jsonl", "s-an-syn", ANALYST_EMAIL, ANALYST_ID, "<synthetic>", 4242],
        )
    finally:
        conn.close()

    rows = _adoption_top_users(agree)
    mine = [r for r in rows if r.get("user_id") == ANALYST_ID]
    assert mine, f"analyst not in the leaderboard: {[r.get('user_id') for r in rows]}"

    assert mine[0]["cost_usd"] == pytest.approx(_adoption_user(agree)["cost_usd"], abs=USD), (
        "the leaderboard's bulk pricing read and the drill-down's per-user "
        "one must select the same sessions — a row one prices and the other "
        "does not is the same user reported as costing two different amounts"
    )


def test_adoption_leaderboard_row_carries_a_cost_at_all(agree):
    """Guards the gap this closed: the row used to carry `tokens` and no cost
    field whatsoever, so the column could not be added in the template alone."""
    rows = _adoption_top_users(agree)
    assert rows, "no leaderboard rows to assert on"
    assert all("cost_usd" in r for r in rows)


def test_telemetry_page_renders_the_cost_card(agree):
    html = _admin_page(agree, "/admin/telemetry")
    assert 'id="ukpi-cost"' in html
    assert "fmtUsd" in html, "the page must format dollars, not print a raw float"


def test_adoption_page_renders_the_cost_card_and_column(agree):
    html = _admin_page(agree, "/admin/adoption")
    assert 'id="k-cost"' in html
    assert '<th class="obs-num">Cost</th>' in html
    assert "fmtUsd" in html


def test_adoption_user_page_renders_the_cost_card(agree):
    html = _admin_page(agree, f"/admin/adoption/users/{ANALYST_ID}")
    assert 'id="k-cost"' in html
    assert "fmtUsd" in html


def test_a_null_cost_renders_as_unknown_not_free(agree):
    """`null` means "could not be priced", which is not $0.00 — the three
    admin pages share `/me/activity`'s rule, so an instance whose pricing is
    unavailable says so instead of quietly reporting free."""
    for path in ("/admin/telemetry", "/admin/adoption", f"/admin/adoption/users/{ANALYST_ID}"):
        html = _admin_page(agree, path)
        assert "if (v == null) return" in html, f"{path} does not distinguish null from zero"


# ---------------------------------------------------------------------------
# Cost is keyed on `users.id`; the adoption numbers beside it match
# `user_id OR username`, so a legacy session (ingested before the v45 backfill,
# `user_id IS NULL`) counts toward the tokens but cannot be priced. The card
# must not claim those tokens were priced when they were not.
# ---------------------------------------------------------------------------


def test_drill_down_reports_how_many_sessions_the_cost_could_not_price(agree):
    """`cost_unpriced_sessions` is the gap between the sessions the tokens
    counted and the ones pricing could attribute. It is always present and
    never negative, so the template can branch on it without guessing."""
    d = _adoption_user(agree)
    assert "cost_unpriced_sessions" in d
    assert isinstance(d["cost_unpriced_sessions"], int)
    # The seeded sessions all carry a user_id, so pricing covers them all.
    assert d["cost_unpriced_sessions"] == 0

    # Now add the row this field exists for: a pre-v45 session with no
    # user_id, attributable only by the email local-part. The adoption read
    # counts it (`user_id = :uid OR username = :uname`); pricing cannot.
    before_sessions, before_cost = d["sessions"], d["cost_usd"]
    conn = get_system_db()
    try:
        conn.execute(
            "INSERT INTO usage_session_summary "
            "(session_file, session_id, username, user_id, primary_model, started_at, "
            " active_seconds, wall_seconds, user_messages, tool_calls, tool_errors, "
            " input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, "
            " processor_version) "
            "VALUES (?, ?, ?, NULL, ?, current_timestamp - INTERVAL 1 HOUR, "
            "        60, 60, 1, 1, 0, 5, 7, 0, 0, 1)",
            [f"{ANALYST_ID}/legacy.jsonl", "s-an-legacy", ANALYST_EMAIL.split("@")[0], MODEL],
        )
    finally:
        conn.close()

    after = _adoption_user(agree)
    assert after["sessions"] == before_sessions + 1, "the legacy session must count toward activity"
    assert after["cost_unpriced_sessions"] == 1, "and must be reported as something pricing missed"
    # The whole point: the tokens grew, the cost did not.
    assert after["tokens"] > d["tokens"]
    assert after["cost_usd"] == pytest.approx(before_cost, abs=USD)


def test_cost_card_stops_claiming_priced_when_sessions_are_unpriced(agree):
    """The sub-label used to read "those tokens, priced" unconditionally —
    false exactly when it mattered. It now branches on the count above."""
    html = _admin_page(agree, f"/admin/adoption/users/{ANALYST_ID}")
    assert 'id="k-cost-sub"' in html, "the sub-label must be addressable to be corrected"
    assert "cost_unpriced_sessions" in html
    assert "not priced" in html


def test_unpriced_sessions_carry_their_token_magnitude(agree):
    """A count cannot separate a trivial legacy session from an expensive one,
    so the card would warn identically about either (Devin Review on #2375).
    The magnitude comes from the same pair of reads the count does."""
    d = _adoption_user(agree)
    assert d["cost_unpriced_sessions"] == 0
    assert d["cost_unpriced_tokens"] == 0

    conn = get_system_db()
    try:
        conn.execute(
            "INSERT INTO usage_session_summary "
            "(session_file, session_id, username, user_id, primary_model, started_at, "
            " active_seconds, wall_seconds, user_messages, tool_calls, tool_errors, "
            " input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens, "
            " processor_version) "
            "VALUES (?, ?, ?, NULL, ?, current_timestamp - INTERVAL 1 HOUR, "
            "        60, 60, 1, 1, 0, 4000, 1000, 0, 0, 1)",
            [f"{ANALYST_ID}/legacy-big.jsonl", "s-an-legacy-big", ANALYST_EMAIL.split("@")[0], MODEL],
        )
    finally:
        conn.close()

    after = _adoption_user(agree)
    assert after["cost_unpriced_sessions"] == 1
    assert after["cost_unpriced_tokens"] == 5000, (
        "the warning must say how much went unpriced, not merely that something did"
    )
