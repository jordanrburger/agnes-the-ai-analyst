from __future__ import annotations

import duckdb
import pytest

from src.db import _ensure_schema
from src.duckdb_conn import _open_duckdb
from src.repositories.access_tokens import AccessTokenRepository
from src.repositories.notifications import TelegramRepository
from src.repositories.oauth_clients import OAuthClientsRepository, _hash
from src.repositories.source_connections import SourceConnectionsRepository


class _RacedCommit:
    def __init__(self, conn: duckdb.DuckDBPyConnection, racing_sql: str, params: list) -> None:
        self._conn = conn
        self._racing = (racing_sql, params)

    def execute(self, sql, *args):
        if sql == "COMMIT" and self._racing:
            racing_sql, params = self._racing
            self._racing = None
            self._conn.cursor().execute(racing_sql, params)
        return self._conn.execute(sql, *args)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def _device_token(conn):
    AccessTokenRepository(conn).create_replacing_device_token(
        id="pat-1", user_id="u1", name="laptop", token_hash="h", prefix="p", cap=5
    )


def _oauth_pair(conn):
    OAuthClientsRepository(conn).save_token_pair("c1", "u1", ["mcp"], None, "access-1", 1, "refresh-1", 2)


def _source_connection(conn):
    SourceConnectionsRepository(conn).create(id="sc-1", name="kbc", source_type="keboola", config={})


def _telegram_link(conn):
    TelegramRepository(conn).link_with_code("u1", "code-1", 600)


CASES = [
    pytest.param(
        _device_token,
        "INSERT INTO personal_access_tokens (id, user_id, name, token_hash, prefix) VALUES (?, 'u2', 'x', 'x', 'x')",
        ["pat-1"],
        id="access_tokens.create_replacing_device_token",
    ),
    pytest.param(
        _oauth_pair,
        "INSERT INTO oauth_access_tokens (token, client_id) VALUES (?, 'c2')",
        [_hash("access-1")],
        id="oauth_clients.save_token_pair",
    ),
    pytest.param(
        _source_connection,
        "INSERT INTO source_connections (id, name, source_type, config) VALUES (?, 'other', 'keboola', '{}')",
        ["sc-1"],
        id="source_connections.create",
    ),
    pytest.param(
        _telegram_link,
        "INSERT INTO telegram_links (user_id, chat_id) VALUES (?, 7)",
        ["u1"],
        id="notifications.link_with_code",
    ),
]


@pytest.mark.parametrize(("call", "racing_sql", "params"), CASES)
def test_failed_commit_surfaces_its_own_error(tmp_path, call, racing_sql, params):
    conn = _open_duckdb(str(tmp_path / "system.duckdb"))
    _ensure_schema(conn)
    conn.execute("INSERT INTO pending_codes (code, chat_id) VALUES ('code-1', 42)")

    with pytest.raises(duckdb.TransactionException, match="constraint violation"):
        call(_RacedCommit(conn, racing_sql, params))

    conn.execute("BEGIN TRANSACTION")
    conn.execute("ROLLBACK")
    conn.close()
