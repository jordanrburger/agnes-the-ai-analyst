from __future__ import annotations

import json
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from connectors.bigquery import delegated as sa_bq
from connectors.bigquery.access import BqProjects
from connectors.mcp.oauth_client import OAuthTokenError, TokenSet
from src.source_access import credentials
from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal
from tests.db_pg.test_source_access_credentials_pg import CONN, INVALID_GRANT, _save, env  # noqa: F401

PROJECT = "billing-proj"
JOB = {"projectId": PROJECT, "jobId": "job-1", "location": "US"}
SCHEMA = {"fields": [{"name": "n", "type": "INTEGER", "mode": "NULLABLE"}]}


class FakeBigQuery:
    def __init__(self, lapsed_token: str):
        self.lapsed_token = lapsed_token
        self.requests: list[tuple[str, str, str]] = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def _answer(self, method: str, path: str, token: str) -> tuple[int, dict]:
        first = not self.requests
        self.requests.append((method, path.split("?")[0], token))
        if token == self.lapsed_token and not first:
            return 401, {"error": {"code": 401, "message": "Request had invalid authentication credentials."}}
        if method == "POST" and path.endswith("/queries"):
            return 200, {"kind": "bigquery#queryResponse", "jobReference": JOB, "jobComplete": False}
        if "/queries/" in path:
            return 200, {
                "kind": "bigquery#getQueryResultsResponse",
                "jobReference": JOB,
                "jobComplete": True,
                "schema": SCHEMA,
                "totalRows": "1",
                "rows": [{"f": [{"v": "7"}]}],
            }
        return 200, {
            "kind": "bigquery#job",
            "id": f"{PROJECT}:US.job-1",
            "jobReference": JOB,
            "configuration": {"query": {"query": "SELECT 7 AS n"}, "jobType": "QUERY"},
            "status": {"state": "DONE"},
            "statistics": {"query": {"totalBytesProcessed": "10", "totalBytesBilled": "10"}},
        }

    def _handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _serve(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    self.rfile.read(length)
                token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
                status, body = fake._answer(method, self.path, token)
                payload = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                self._serve("GET")

            def do_POST(self):
                self._serve("POST")

            def log_message(self, *args):
                return None

        return Handler

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class _Service:
    projects = BqProjects(billing=PROJECT, data="data-proj")


@pytest.fixture
def bigquery_at(env, monkeypatch):  # noqa: F811
    from google.api_core.client_options import ClientOptions
    from google.cloud import bigquery

    monkeypatch.setattr(sa_bq, "resolve_passthrough_human", lambda user: PassthroughHuman("u1", "u1@example.com"))
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: _Service())
    monkeypatch.setattr(sa_bq, "_default_location", lambda: None)
    real_client = bigquery.Client
    servers: list[FakeBigQuery] = []

    def _client(*args, client_options=None, **kwargs):
        options = ClientOptions(api_endpoint=servers[-1].endpoint)
        return real_client(*args, client_options=options, **kwargs)

    monkeypatch.setattr(bigquery, "Client", _client)

    def start(lapsed_token: str) -> FakeBigQuery:
        servers.append(FakeBigQuery(lapsed_token))
        return servers[-1]

    return env, start


def _read():
    bq = sa_bq.user_bq_access({"id": "u1", "email": "u1@example.com"}, session_id=None)
    try:
        return sa_bq.run_user_query_to_arrow(bq, "SELECT 7 AS n", timeout_s=30)
    except SourceAccessRefusal:
        raise
    except Exception as exc:
        refusal = sa_bq.map_user_bigquery_error(exc, bq)
        if refusal is not None:
            raise refusal from exc
        raise


def test_a_token_that_lapses_while_the_query_runs_is_renewed_and_the_query_finishes(bigquery_at):
    (repo, google, audits), start = bigquery_at
    _save(repo, expires_in=3600)
    with start("at-1") as server:
        table, _info = _read()
    assert table.column("n").to_pylist() == [7]
    assert google.calls == 1
    row = repo.get(CONN, "u1")
    assert row["status"] == "active"
    assert row["access_token"] == "new-for-rt-1"
    assert [t for _m, _p, t in server.requests][-1] == "new-for-rt-1"
    assert audits == []


def test_a_lapse_whose_grant_was_revoked_expires_the_credential(bigquery_at):
    (repo, google, _audits), start = bigquery_at
    _save(repo, expires_in=3600)

    def revoked(rt):
        raise OAuthTokenError(INVALID_GRANT)

    google.behaviour = revoked
    with start("at-1"), pytest.raises(SourceAccessRefusal) as refused:
        _read()
    assert refused.value.reason == "credential_expired"
    assert refused.value.user_id == "u1"
    assert repo.get(CONN, "u1")["status"] == "expired"


def test_a_401_the_renewal_cannot_cure_never_expires_the_credential(bigquery_at):
    (repo, google, audits), start = bigquery_at
    _save(repo, expires_in=3600)
    google.behaviour = lambda rt: TokenSet("at-1", None, 3599, None)
    with start("at-1"), pytest.raises(SourceAccessRefusal) as refused:
        _read()
    assert refused.value.reason == "source_unavailable"
    row = repo.get(CONN, "u1")
    assert row["status"] == "active"
    assert credentials._as_utc(row["expires_at"]) <= datetime.now(UTC) + timedelta(seconds=1)
    assert [a["action"] for a in audits] == [credentials.AUDIT_CREDENTIAL_REJECTED]


def test_a_token_with_less_life_than_the_read_deadline_is_renewed_before_use(env, monkeypatch):  # noqa: F811
    repo, google, _ = env
    monkeypatch.setattr(sa_bq, "query_timeout_s", lambda: 600.0)
    _save(repo, expires_in=300)
    token, _generation = credentials.get_valid_access_token("u1", CONN)
    assert token == "new-for-rt-1"
    assert google.calls == 1


def test_the_renewal_floor_clears_google_auths_own_expiry_threshold():
    from google.auth._helpers import REFRESH_THRESHOLD

    assert credentials._RENEWAL_MIN_LIFETIME_S > REFRESH_THRESHOLD.total_seconds()


def test_a_renewal_never_hands_google_auth_a_token_it_would_refuse_as_expired(env):  # noqa: F811
    repo, google, _ = env
    _save(repo, access="at-2", expires_in=120)
    generation = repo.get(CONN, "u1")["generation"]
    held = sa_bq._renewing_credentials("u1", "at-1", generation, PROJECT)

    held.refresh(None)

    assert held.token == "new-for-rt-1"
    assert google.calls == 1


def test_a_failed_renewal_refuses_rather_than_handing_back_a_token_google_auth_would_refuse(env):  # noqa: F811
    from google.auth.exceptions import RefreshError

    from connectors.mcp.oauth_client import OAuthTransportError

    repo, google, _ = env
    _save(repo, access="at-2", expires_in=120)
    generation = repo.get(CONN, "u1")["generation"]

    def unreachable(rt):
        raise OAuthTransportError("connection reset")

    google.behaviour = unreachable
    held = sa_bq._renewing_credentials("u1", "at-1", generation, PROJECT)

    with pytest.raises(RefreshError) as failed:
        held.refresh(None)

    assert isinstance(failed.value.__cause__, SourceAccessRefusal)
    assert failed.value.__cause__.reason == "source_unavailable"
