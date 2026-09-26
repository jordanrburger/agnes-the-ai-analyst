"""People search — ``UsersPgRepository.search_people`` and ``GET
/api/artifacts/people`` (spec §1 "People search").

PG-side by necessity: the exclusion rule depends on ``kind``, a PG-only
column (A3 ratchet), so a DuckDB-backed instance cannot run this query at
all and gets the typed ``501`` instead (pinned by the repo-level stub, not
re-tested here). Route fixture pattern follows
``tests/db_pg/test_artifact_summaries_api_pg.py``.
"""

from __future__ import annotations

import pytest

from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper

# ---------------------------------------------------------------------------
# repository-level tests
# ---------------------------------------------------------------------------


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    from src.repositories.users_pg import UsersPgRepository

    return UsersPgRepository(pg_engine)


def _mk_user(pg_engine, *, id, email, name=None, active=True, kind=None):
    import sqlalchemy as sa

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO users (id, email, name, active, kind, created_at) "
                "VALUES (:id, :email, :name, :active, COALESCE(:kind, 'human'), now()) "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": id, "email": email, "name": name, "active": active, "kind": kind},
        )


def test_percent_and_underscore_are_literal(pg_engine, repo):
    # "underscore_bob" contains a literal "_b"; "axbxyz" contains "xb" but no
    # literal underscore -- only an ESCAPEd search tells them apart.
    _mk_user(pg_engine, id="u-lit1", email="underscore_bob@example.com", name="Bob")
    _mk_user(pg_engine, id="u-lit2", email="axbxyz@example.com", name="Ann")

    matches = repo.search_people("_b", exclude_user_id="caller", limit=10)
    assert [m["user_id"] for m in matches] == ["u-lit1"]

    none_matches = repo.search_people("%%", exclude_user_id="caller", limit=10)
    assert none_matches == []


def test_excludes_service_inactive_and_caller(pg_engine, repo):
    _mk_user(pg_engine, id="u-active", email="active-match@example.com", name="Match")
    _mk_user(pg_engine, id="u-inactive", email="inactive-match@example.com", name="Match", active=False)
    _mk_user(pg_engine, id="u-service", email="service-match@example.com", name="Match", kind="service")
    _mk_user(pg_engine, id="u-system", email="system-match@example.com", name="Match", kind="system")
    _mk_user(pg_engine, id="u-caller", email="caller-match@example.com", name="Match")

    matches = repo.search_people("match", exclude_user_id="u-caller", limit=10)
    assert {m["user_id"] for m in matches} == {"u-active"}


def test_returns_only_human_accounts_like_the_share_resolver(pg_engine, repo):
    """The picker must offer exactly the accounts ``_resolve_share_users``
    will accept as a grantee — human only. It used to exclude just the
    service and system kinds, so any other non-human kind was offered and
    then refused on save (PR #2961 review, round 2)."""
    _mk_user(pg_engine, id="u-human", email="kind-match@example.com", name="Match")
    _mk_user(pg_engine, id="u-bot", email="bot-match@example.com", name="Match", kind="bot")

    matches = repo.search_people("match", exclude_user_id="caller", limit=10)
    assert {m["user_id"] for m in matches} == {"u-human"}


def test_cap_10(pg_engine, repo):
    for i in range(15):
        _mk_user(pg_engine, id=f"u-cap-{i}", email=f"cap{i}@example.com", name="Capped")

    matches = repo.search_people("capped", exclude_user_id="caller", limit=10)
    assert len(matches) == 10


def test_only_three_fields(pg_engine, repo):
    _mk_user(pg_engine, id="u-fields", email="fields@example.com", name="Fields")

    matches = repo.search_people("fields", exclude_user_id="caller", limit=10)
    assert len(matches) == 1
    assert set(matches[0].keys()) == {"user_id", "email", "name"}


# ---------------------------------------------------------------------------
# route-level tests
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _create_other(seeded_app_both):
    from src.repositories import users_repo

    users_repo().create(id="findme1", email="findme@example.com", name="Findme")


def test_min_length(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.get("/api/artifacts/people", params={"q": "a"}, headers=me)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_query"

    r = c.get("/api/artifacts/people", params={"q": "a" * 65}, headers=me)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_query"


def test_duckdb_fails_clean_with_typed_501(state_backend, seeded_app_both):
    """The DuckDB-backed instance never gets an unhandled 500: ``users_repo()
    .search_people`` raises ``RequiresPostgresBackend`` on that backend, and
    ``app/main.py``'s handler translates it to a typed ``501`` before the
    route's own 422/rate-limit checks even run."""
    if state_backend != "duckdb":
        pytest.skip("PG side is covered by the other tests in this file")
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.get("/api/artifacts/people", params={"q": "findme"}, headers=me)
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def test_disabled_feature_is_404_artifacts_disabled(state_backend, seeded_app_both, monkeypatch):
    """Gated on ``artifacts.enabled`` like ``mint_embed_codes`` (spec §1) —
    a caller who is otherwise entitled still gets the feature's own
    "this instance doesn't have Artifacts" shape, not the query/rate logic
    below it."""
    _skip_unless_pg(state_backend)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False, "host": ""})
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.get("/api/artifacts/people", params={"q": "findme"}, headers=me)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifacts_disabled"


def test_anonymous_401(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    r = c.get("/api/artifacts/people", params={"q": "findme"})
    assert r.status_code == 401


def test_non_admin_allowed(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    _create_other(seeded_app_both)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.get("/api/artifacts/people", params={"q": "findme"}, headers=me)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data == [{"user_id": "findme1", "email": "findme@example.com", "name": "Findme"}]


def test_rate_limited_after_30(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    _create_other(seeded_app_both)
    c, me = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    # `_check_people_rate` buckets by `int(time.time() // 60)`; freeze it so
    # 30 requests made in real wall-clock time never straddle a minute
    # boundary and land in two different (under-cap) buckets (final-review
    # finding B9).
    monkeypatch.setattr("time.time", lambda: 1_700_000_000.0)

    for _ in range(30):
        assert c.get("/api/artifacts/people", params={"q": "findme"}, headers=me).status_code == 200

    r = c.get("/api/artifacts/people", params={"q": "findme"}, headers=me)
    assert r.status_code == 429 and r.json()["detail"]["error"] == "rate_limited"
