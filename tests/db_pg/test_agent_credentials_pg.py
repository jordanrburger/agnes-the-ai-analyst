"""``agent_credentials`` — the secrets an agent holds in its own right, on Postgres.

PG-only by necessity (A3 PG-first ratchet): there is no DuckDB sibling to
parametrize against. What is pinned is what the forward path relies on:

- the value round-trips and is never part of any metadata read;
- a ciphertext copied onto another row (another agent, another target) is
  treated as NO credential — the envelope binds a value to its own row;
- a rotation replaces the value in place (one row per binding);
- the rows die with the agent.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine, monkeypatch):
    from alembic.config import Config
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        for agent_id in ("ag_1", "ag_2"):
            conn.execute(
                sa.text("INSERT INTO agents (id, owner_user_id, name, slug) VALUES (:id, 'u_owner', :id, :id)"),
                {"id": agent_id},
            )

    from src.repositories.agent_credentials_pg import AgentCredentialsPgRepository

    return AgentCredentialsPgRepository(pg_engine)


class TestRoundTrip:
    def test_the_value_comes_back_only_through_get_secret(self, repo):
        repo.upsert("ag_1", "mcp_source", "src_x", "tok-agent", config=None, actor_id="u_owner")
        assert repo.get_secret("ag_1", "mcp_source", "src_x") == "tok-agent"
        meta = repo.get("ag_1", "mcp_source", "src_x")
        assert meta is not None
        assert meta["kind"] == "mcp_source"
        assert meta["ref"] == "src_x"
        assert meta["config"] == {}
        assert meta["created_by"] == "u_owner"
        assert meta["updated_by"] == "u_owner"
        assert meta["updated_at"] is not None
        assert "tok-agent" not in repr(meta)
        assert not any(k.startswith("secret") for k in meta)

    def test_missing_binding_is_none(self, repo):
        assert repo.get_secret("ag_1", "mcp_source", "src_nope") is None
        assert repo.get("ag_1", "mcp_source", "src_nope") is None

    def test_config_round_trips(self, repo):
        cfg = {"allowed_repos": ["acme/app", "acme/*"]}
        repo.upsert("ag_1", "git", "github.com", "ghp_x", config=cfg, actor_id="u_owner")
        assert repo.get("ag_1", "git", "github.com")["config"] == cfg
        assert repo.get_secret("ag_1", "git", "github.com") == "ghp_x"

    def test_list_for_agent_has_no_values_and_only_that_agent(self, repo):
        repo.upsert("ag_1", "mcp_source", "src_x", "v1", config=None, actor_id="u_owner")
        repo.upsert("ag_1", "git", "github.com", "v2", config={"allowed_repos": ["a/b"]}, actor_id="u_owner")
        repo.upsert("ag_2", "mcp_source", "src_x", "v3", config=None, actor_id="u_owner")
        rows = repo.list_for_agent("ag_1")
        assert {(r["kind"], r["ref"]) for r in rows} == {("mcp_source", "src_x"), ("git", "github.com")}
        for r in rows:
            assert "v1" not in repr(r) and "v2" not in repr(r)


class TestRotation:
    def test_a_second_upsert_replaces_the_value_in_place(self, repo, pg_engine):
        repo.upsert("ag_1", "mcp_source", "src_x", "old", config=None, actor_id="u_owner")
        first_id = repo.get("ag_1", "mcp_source", "src_x")["id"]
        repo.upsert("ag_1", "mcp_source", "src_x", "new", config=None, actor_id="u_admin")
        meta = repo.get("ag_1", "mcp_source", "src_x")
        assert meta["id"] == first_id
        assert meta["created_by"] == "u_owner"
        assert meta["updated_by"] == "u_admin"
        assert repo.get_secret("ag_1", "mcp_source", "src_x") == "new"
        with pg_engine.connect() as conn:
            n = conn.execute(sa.text("SELECT COUNT(*) FROM agent_credentials")).scalar()
        assert n == 1


class TestRowBinding:
    def _copy_ciphertext(self, pg_engine, *, src: tuple, dst: tuple) -> None:
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE agent_credentials SET secret_value_enc = ("
                    "  SELECT secret_value_enc FROM agent_credentials"
                    "  WHERE agent_id = :sa AND binding_kind = :sk AND binding_ref = :sr)"
                    " WHERE agent_id = :da AND binding_kind = :dk AND binding_ref = :dr"
                ),
                {"sa": src[0], "sk": src[1], "sr": src[2], "da": dst[0], "dk": dst[1], "dr": dst[2]},
            )

    def test_ciphertext_copied_to_another_agent_reads_as_missing(self, repo, pg_engine, caplog):
        repo.upsert("ag_1", "mcp_source", "src_x", "agent-one-token", config=None, actor_id="u_owner")
        repo.upsert("ag_2", "mcp_source", "src_x", "agent-two-token", config=None, actor_id="u_owner")
        self._copy_ciphertext(pg_engine, src=("ag_1", "mcp_source", "src_x"), dst=("ag_2", "mcp_source", "src_x"))
        with caplog.at_level("ERROR"):
            assert repo.get_secret("ag_2", "mcp_source", "src_x") is None
        assert any(r.levelname == "ERROR" for r in caplog.records)
        assert "agent-one-token" not in caplog.text
        # The original row is untouched.
        assert repo.get_secret("ag_1", "mcp_source", "src_x") == "agent-one-token"

    def test_ciphertext_copied_to_another_target_reads_as_missing(self, repo, pg_engine):
        repo.upsert("ag_1", "mcp_source", "src_x", "for-x", config=None, actor_id="u_owner")
        repo.upsert("ag_1", "mcp_source", "src_y", "for-y", config=None, actor_id="u_owner")
        self._copy_ciphertext(pg_engine, src=("ag_1", "mcp_source", "src_x"), dst=("ag_1", "mcp_source", "src_y"))
        assert repo.get_secret("ag_1", "mcp_source", "src_y") is None

    def test_a_bare_non_envelope_ciphertext_reads_as_missing(self, repo, pg_engine):
        from app.secrets_vault import encrypt_secret

        repo.upsert("ag_1", "mcp_source", "src_x", "real", config=None, actor_id="u_owner")
        with pg_engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE agent_credentials SET secret_value_enc = :v"),
                {"v": encrypt_secret("plain-not-an-envelope")},
            )
        assert repo.get_secret("ag_1", "mcp_source", "src_x") is None


class TestDeletion:
    def test_delete_reports_whether_a_row_existed(self, repo):
        repo.upsert("ag_1", "mcp_source", "src_x", "v", config=None, actor_id="u_owner")
        assert repo.delete("ag_1", "mcp_source", "src_x") is True
        assert repo.delete("ag_1", "mcp_source", "src_x") is False
        assert repo.get_secret("ag_1", "mcp_source", "src_x") is None

    def test_delete_for_agent_drops_only_that_agents_rows(self, repo):
        repo.upsert("ag_1", "mcp_source", "src_x", "v", config=None, actor_id="u_owner")
        repo.upsert("ag_1", "git", "github.com", "v", config={"allowed_repos": ["a/b"]}, actor_id="u_owner")
        repo.upsert("ag_2", "mcp_source", "src_x", "v", config=None, actor_id="u_owner")
        assert repo.delete_for_agent("ag_1") == 2
        assert repo.list_for_agent("ag_1") == []
        assert len(repo.list_for_agent("ag_2")) == 1

    def test_hard_deleting_the_agent_cascades(self, repo, pg_engine):
        repo.upsert("ag_1", "mcp_source", "src_x", "v", config=None, actor_id="u_owner")
        with pg_engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM agents WHERE id = 'ag_1'"))
        assert repo.list_for_agent("ag_1") == []


class TestConstraints:
    def test_unknown_binding_kind_is_refused_by_the_table(self, repo):
        with pytest.raises(ValueError):
            repo.upsert("ag_1", "slack", "x", "v", config=None, actor_id="u_owner")

    def test_empty_value_is_refused(self, repo):
        with pytest.raises(ValueError):
            repo.upsert("ag_1", "mcp_source", "src_x", "", config=None, actor_id="u_owner")


def test_factory_is_pg_only():
    from src.repositories import _REGISTRY, PG

    assert set(_REGISTRY["agent_credentials"]) == {PG}
