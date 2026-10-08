from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", "TWMxHbnAmXbo9lHXNfLC8_ItqIYWatKQ_rOx1Vgg1yA=")
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, name) VALUES ('u1', 'u1@example.com', 'u1')"))

    from src.repositories.source_oauth_flows_pg import SourceOAuthFlowsPgRepository

    return SourceOAuthFlowsPgRepository(pg_engine)


def test_consume_returns_flow_once(repo):
    repo.create("n1", "u1", "bigquery", "verifier-abc")
    flow = repo.consume("n1")
    assert flow["user_id"] == "u1"
    assert flow["connection_key"] == "bigquery"
    assert flow["code_verifier"] == "verifier-abc"
    assert repo.consume("n1") is None


def test_unknown_nonce_is_absent(repo):
    assert repo.consume("nope") is None


def test_flow_expires_after_600_seconds(repo):
    repo.create("fresh", "u1", "bigquery", "v")
    repo.create("stale", "u1", "bigquery", "v")
    later = datetime.now(UTC) + timedelta(seconds=601)
    assert repo.consume("stale", now=later) is None
    assert repo.consume("stale") is None
    within = datetime.now(UTC) + timedelta(seconds=300)
    assert repo.consume("fresh", now=within)["code_verifier"] == "v"


def test_concurrent_consume_yields_exactly_one_winner(repo):
    from concurrent.futures import ThreadPoolExecutor

    repo.create("race", "u1", "bigquery", "v")
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: repo.consume("race"), range(8)))
    assert len([r for r in results if r is not None]) == 1


def test_verifier_is_ciphertext_at_rest(repo, pg_engine):
    repo.create("n1", "u1", "bigquery", "plain-verifier")
    with pg_engine.connect() as conn:
        raw = conn.execute(sa.text("SELECT code_verifier_enc FROM source_oauth_flows")).scalar_one()
    assert b"plain-verifier" not in bytes(raw)


def test_create_sweeps_flows_past_the_ttl(repo, pg_engine):
    repo.create("old", "u1", "bigquery", "v")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE source_oauth_flows SET created_at = CURRENT_TIMESTAMP - interval '2 hours'"))
    repo.create("new", "u1", "bigquery", "v")
    with pg_engine.connect() as conn:
        nonces = {r[0] for r in conn.execute(sa.text("SELECT nonce FROM source_oauth_flows"))}
    assert nonces == {"new"}
