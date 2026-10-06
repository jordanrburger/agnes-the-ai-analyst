from __future__ import annotations


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _client(backend, tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client(backend, tmp_path, monkeypatch, pg_engine)


def _create(client, token, **extra) -> dict:
    r = client.post("/api/v1/agents", json={"name": "Runner", **extra}, headers=_auth(token))
    assert r.status_code == 201, r.text
    return r.json()


def _source(source_id: str, *, scope: str, auth_method: str = "bearer") -> str:
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(
        id=source_id,
        name=f"name-{source_id}",
        transport="http",
        url="https://mcp.example.com/mcp",
        scope=scope,
        auth_method=auth_method,
    )
    return source_id


def _put(client, token, agent_id, modes):
    return client.put(f"/api/v1/agents/{agent_id}", json={"sign_in_modes": modes}, headers=_auth(token))


class TestPostgres:
    def test_each_person_by_default_and_the_owner_sets_one_connection_at_a_time(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        linear = _source("src_linear", scope="per_user")
        gmail = _source("src_gmail", scope="per_user", auth_method="oauth")
        agent = _create(client, token)
        assert agent["sign_in_modes"] == {}

        on = _put(client, token, agent["id"], {linear: "owner"})
        assert on.status_code == 200, on.text
        assert on.json()["sign_in_modes"] == {linear: "owner"}

        both = _put(client, token, agent["id"], {linear: "owner", gmail: "owner_only"})
        assert both.json()["sign_in_modes"] == {gmail: "owner_only", linear: "owner"}
        fetched = client.get(f"/api/v1/agents/{agent['id']}", headers=_auth(token)).json()
        assert fetched["sign_in_modes"] == {gmail: "owner_only", linear: "owner"}

        back = _put(client, token, agent["id"], {linear: "each_person", gmail: "owner_only"})
        assert back.json()["sign_in_modes"] == {gmail: "owner_only"}

    def test_only_a_personal_sign_in_has_a_mode(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        shared_login = _source("src_runner", scope="shared")
        agent = _create(client, token)
        for bad in ({shared_login: "owner"}, {"src_missing": "owner_only"}):
            resp = _put(client, token, agent["id"], bad)
            assert resp.status_code == 400, resp.text
            assert resp.json()["detail"]["code"] == "not_a_personal_sign_in"

    def test_an_unknown_mode_is_refused(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        linear = _source("src_linear", scope="per_user")
        agent = _create(client, token)
        resp = _put(client, token, agent["id"], {linear: "everyone"})
        assert resp.status_code == 400, resp.text
        assert resp.json()["detail"]["code"] == "invalid_sign_in_mode"

    def test_create_can_start_with_a_mode(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        linear = _source("src_linear", scope="per_user")
        assert _create(client, token, sign_in_modes={linear: "owner"})["sign_in_modes"] == {linear: "owner"}

    def test_the_policy_reads_the_stored_modes(self, tmp_path, monkeypatch, pg_engine):
        from app.api.mcp_policy import agent_sign_in_modes

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        linear = _source("src_linear", scope="per_user")
        agent = _create(client, token)
        assert agent_sign_in_modes(agent["id"]) == {}
        _put(client, token, agent["id"], {linear: "owner_only"})
        assert agent_sign_in_modes(agent["id"]) == {linear: "owner_only"}


class TestAgentDelete:
    def test_deleting_the_agent_drops_its_sign_in_modes(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import agent_connection_sign_ins_repo

        client, token = _client("pg", tmp_path, monkeypatch, pg_engine)
        linear = _source("src_linear", scope="per_user")
        agent = _create(client, token, sign_in_modes={linear: "owner"})
        assert agent_connection_sign_ins_repo().modes_for_agent(agent["id"]) == {linear: "owner"}

        resp = client.delete(f"/api/v1/agents/{agent['id']}", headers=_auth(token))
        assert resp.status_code in (200, 204), resp.text
        assert agent_connection_sign_ins_repo().modes_for_agent(agent["id"]) == {}


class TestDuckDB:
    def test_setting_a_mode_answers_the_typed_501(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("duckdb", tmp_path, monkeypatch, pg_engine)
        agent = _create(client, token)
        resp = _put(client, token, agent["id"], {"src_linear": "owner"})
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"

    def test_the_default_mode_is_a_no_op(self, tmp_path, monkeypatch, pg_engine):
        client, token = _client("duckdb", tmp_path, monkeypatch, pg_engine)
        agent = _create(client, token)
        resp = _put(client, token, agent["id"], {"src_linear": "each_person"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["sign_in_modes"] == {}


class TestRepository:
    def test_replace_records_who_set_a_mode_and_drops_the_default(self, tmp_path, monkeypatch, pg_engine):
        import sqlalchemy as sa

        from src.repositories import agent_connection_sign_ins_repo

        _client("pg", tmp_path, monkeypatch, pg_engine)
        repo = agent_connection_sign_ins_repo()
        repo.replace("ag1", {"src_a": "owner", "src_b": "owner_only"}, "owner1")
        repo.replace("ag1", {"src_a": "owner", "src_b": "each_person", "src_c": "owner_only"}, "owner2")

        assert repo.modes_for_agent("ag1") == {"src_a": "owner", "src_c": "owner_only"}
        assert repo.modes_for_agents(["ag1", "ag2"]) == {"ag1": {"src_a": "owner", "src_c": "owner_only"}}
        with pg_engine.connect() as conn:
            by = dict(conn.execute(sa.text("SELECT source_id, set_by FROM agent_connection_sign_ins")).all())
        assert by == {"src_a": "owner1", "src_c": "owner2"}
