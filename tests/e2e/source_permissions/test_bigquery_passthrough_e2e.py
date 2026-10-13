from __future__ import annotations

import json
import os
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.source_access.refusals import SourceAccessRefusal
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.helpers.analytics_catalog import GateCatalog

PROJECT_ENV = "AGNES_E2E_BQ_SANDBOX_PROJECT"
LOCATION_ENV = "AGNES_E2E_BQ_SANDBOX_LOCATION"
DEFAULT_LOCATION = "us-central1"
SANDBOX_DIR = Path(__file__).resolve().parent
EXPECTED = json.loads((SANDBOX_DIR / "expected-matrix.json").read_text(encoding="utf-8"))
MEASURED = json.loads((SANDBOX_DIR / "measured-2026-09-30.json").read_text(encoding="utf-8"))
PERSONAS = tuple(EXPECTED)

TABLES = {
    "v_employees": ("dv_general", "v_employees"),
    "v_orders": ("dv_general", "v_orders"),
    "v_audit_log": ("dv_restricted", "v_audit_log"),
    "v_orders_mixed": ("dv_mixed", "v_orders_mixed"),
    "v_salaries": ("dv_mixed", "v_salaries"),
    "hr_employees": ("src_hr", "employees"),
}

QUERIES = {
    "v_employees COUNT(*)": ("SELECT COUNT(*) FROM v_employees", "scalar"),
    "v_employees id,name,dept": ("SELECT id, name, department FROM v_employees", "names"),
    "v_employees salary (Finance)": ("SELECT id, salary FROM v_employees", "column"),
    "v_employees ssn (PII)": ("SELECT id, ssn FROM v_employees", "column"),
    "v_orders by region": ("SELECT region, COUNT(*) AS n FROM v_orders GROUP BY region", "groups"),
    "dv_restricted.v_audit_log": ("SELECT COUNT(*) FROM v_audit_log", "scalar"),
    "dv_mixed.v_orders_mixed": ("SELECT COUNT(*) FROM v_orders_mixed", "scalar"),
    "dv_mixed.v_salaries": ("SELECT COUNT(*) FROM v_salaries", "scalar"),
    "src_hr.employees (přímo)": ("SELECT COUNT(*) FROM hr_employees", "scalar"),
}

IAM_PROBE = "testIamPermissions(getData)"

NOT_RUN_AS_MATRIX_QUERIES = {
    IAM_PROBE: "an IAM permission probe, checked by test_every_persona_holds_exactly_the_recorded_get_data_permissions",
    "v_employees SELECT * (real)": "prose cell; exercised by SELECT_STAR_REAL",
}

SELECT_STAR_REAL = {
    "analyst": (None, 1),
    "hr": (None, 8),
    "finance": ("ssn", 3),
    "none": ("ssn", 1),
    "shared": (None, 8),
}

TRUNCATED_HASH_CELLS = frozenset({("analyst", "v_employees ssn (PII)")})

CONCURRENT_LABELS = (
    "v_employees id,name,dept",
    "dv_mixed.v_salaries",
    "dv_mixed.v_orders_mixed",
    "dv_restricted.v_audit_log",
)

MATRIX = [(persona, label) for persona in PERSONAS for label in QUERIES]

requires_sandbox = pytest.mark.skipif(
    not os.environ.get(PROJECT_ENV),
    reason=f"live BigQuery sandbox e2e: set {PROJECT_ENV} to the provisioned sandbox project",
)


READ_ONLY_SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
SERVICE_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
SERVICE_PERSONA = "shared"
IAM_CREDENTIALS = "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts"


def _mint_token(persona: str, project: str, scope: str = READ_ONLY_SCOPE) -> str:
    import httpx

    account = f"agnes-t-{persona}@{project}.iam.gserviceaccount.com"
    done = subprocess.run(
        ["gcloud", "auth", "print-access-token"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    lines = done.stdout.strip().splitlines()
    if done.returncode != 0 or not lines:
        pytest.fail(
            f"could not get the controller's access token (exit {done.returncode}): {done.stderr.strip()[-500:]}",
            pytrace=False,
        )
    response = httpx.post(
        f"{IAM_CREDENTIALS}/{account}:generateAccessToken",
        headers={"Authorization": f"Bearer {lines[-1].strip()}"},
        json={"scope": [scope], "lifetime": "3600s"},
        timeout=60,
    )
    if response.status_code != 200:
        pytest.fail(
            f"could not mint a read-only access token for {account} (HTTP {response.status_code})",
            pytrace=False,
        )
    return str(response.json()["accessToken"])


class _CredentialStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._rows: dict[tuple[str, str], dict] = {}

    def put(self, user_id: str, access_token: str) -> None:
        with self._lock:
            self._rows[("bigquery", user_id)] = {
                "connection_key": "bigquery",
                "user_id": user_id,
                "status": "active",
                "access_token": access_token,
                "expires_at": datetime.now(UTC) + timedelta(minutes=45),
                "generation": 1,
            }

    def get(self, connection_key: str, user_id: str) -> dict | None:
        with self._lock:
            row = self._rows.get((connection_key, user_id))
            return dict(row) if row is not None else None

    def mark_expired(self, connection_key: str, user_id: str, *, expected_generation: int | None = None) -> bool:
        with self._lock:
            row = self._rows.get((connection_key, user_id))
            if row is None or (expected_generation is not None and row["generation"] != expected_generation):
                return False
            row["status"] = "expired"
            return True


class _ServiceIdentityTrap:
    def __init__(self, projects) -> None:
        self.projects = projects
        self.calls: list[str] = []

    def client(self):
        self.calls.append("client")
        raise AssertionError("the service BigQuery client was used in passthrough mode")

    def duckdb_session(self):
        self.calls.append("duckdb_session")
        raise AssertionError("the service DuckDB BigQuery session was used in passthrough mode")


class _NoRowsAnalytics:
    description = (("c0",),)

    def __init__(self) -> None:
        self.served: list[str] = []

    def execute(self, sql, *args, **kwargs):
        outer = self

        class _Result:
            def fetchall(self):
                return []

            def fetchone(self):
                return ("memory",) if "current_database()" in sql.lower() else None

            def fetchmany(self, _n):
                outer.served.append(sql)
                return []

            def arrow(self):
                outer.served.append(sql)
                raise AssertionError("the analytics connection executed a BigQuery read")

        return _Result()

    def close(self) -> None:
        pass


def _register_tables(tables: dict[str, tuple[str, str]] | None = None, pins: dict[str, str] | None = None) -> None:
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    for name, (dataset, table) in (tables or TABLES).items():
        repo.register(
            id=f"bq.{dataset}.{table}",
            name=name,
            source_type="bigquery",
            bucket=dataset,
            source_table=table,
            query_mode="remote",
            connection_id=(pins or {}).get(name),
        )


def _seed_personas() -> dict[str, dict]:
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    admin_gid = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP)["id"]
    for persona in PERSONAS:
        user_id = f"e2e_{persona}"
        users_repo().create(id=user_id, email=f"{persona}@personas.example.com", name=persona)
        user_group_members_repo().add_member(user_id, admin_gid, source="system_seed")
    return {persona: users_repo().get_by_id(f"e2e_{persona}") for persona in PERSONAS}


@pytest.fixture(scope="module")
def persona_tokens() -> dict[str, str]:
    project = os.environ[PROJECT_ENV]
    return {persona: _mint_token(persona, project) for persona in PERSONAS}


def _prepare_sandbox(monkeypatch, project: str, tokens: dict[str, str]) -> SimpleNamespace:
    import connectors.bigquery.delegated as sa_bq
    from connectors.bigquery.access import BqProjects
    from src.source_access import credentials

    service = _ServiceIdentityTrap(BqProjects(billing=project, data=project))
    analytics = _NoRowsAnalytics()
    store = _CredentialStore()
    set_bigquery_connection_mode("passthrough")
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: service)
    monkeypatch.setattr(sa_bq, "_default_location", lambda: os.environ.get(LOCATION_ENV) or DEFAULT_LOCATION)
    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(analytics), raising=False)
    monkeypatch.setattr(credentials, "_repo", lambda: store)
    credentials.reset_for_tests()
    _register_tables()
    users = _seed_personas()
    for persona, user in users.items():
        store.put(user["id"], tokens[persona])
    return SimpleNamespace(users=users, store=store, service=service, analytics=analytics, project=project)


@pytest.fixture
def sandbox(seeded_app, monkeypatch, persona_tokens):
    from src.source_access import credentials

    yield _prepare_sandbox(monkeypatch, os.environ[PROJECT_ENV], persona_tokens)
    credentials.reset_for_tests()


class _MatrixExecutor:
    def __init__(self, project: str, persona_by_user_id: dict[str, str]) -> None:
        self.project = project
        self.persona_by_user_id = persona_by_user_id

    def _label_for(self, sql: str) -> str:
        for label in CONCURRENT_LABELS:
            registry_name = QUERIES[label][0].rsplit(" FROM ", 1)[1].split()[0]
            dataset, table = TABLES[registry_name]
            if f"`{self.project}.{dataset}.{table}`" in sql:
                return label
        raise AssertionError(f"unplanned statement: {sql}")

    def __call__(self, bq, sql, **kwargs):
        import pyarrow as pa
        from google.api_core import exceptions as gexc

        from connectors.bigquery.delegated import UserBqAccess

        assert isinstance(bq, UserBqAccess)
        label = self._label_for(sql)
        cell = EXPECTED[self.persona_by_user_id[bq.user_id]][label]
        job_info = {"bq_job_id": "offline", "bytes_scanned": None, "bytes_billed": None}
        if isinstance(cell, str) and cell.startswith("DENIED"):
            target = cell.removeprefix("DENIED: ").split(",", 1)[0]
            message = f"Access Denied: Table {self.project}:{target}: User does not have permission to query table."
            raise gexc.Forbidden(message, errors=[{"reason": "accessDenied", "message": message}])
        if QUERIES[label][1] == "names":
            names = cell.split(", ")
            return pa.table({"id": list(range(len(names))), "name": names, "department": ["d"] * len(names)}), job_info
        return pa.table({"n": [int(cell)]}), job_info


@pytest.fixture
def offline_sandbox(seeded_app, monkeypatch):
    import connectors.bigquery.delegated as sa_bq
    from src.source_access import credentials

    prepared = _prepare_sandbox(monkeypatch, "offline-sandbox", {p: f"offline-{p}" for p in PERSONAS})
    executor = _MatrixExecutor(prepared.project, {u["id"]: p for p, u in prepared.users.items()})
    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", executor)
    yield prepared
    credentials.reset_for_tests()


def _run(sandbox, persona: str, sql: str):
    from app.api.query import run_catalog_query

    return run_catalog_query(sql, user=sandbox.users[persona], max_rows=100, timeout_s=120)


def _render(shape: str, rows: list) -> str | None:
    if shape == "scalar":
        return str(rows[0][0])
    ordered = sorted(rows, key=lambda row: row[0])
    if shape == "names":
        return ", ".join(str(row[1]) for row in ordered)
    if shape == "column":
        return ",".join(str(row[1]) for row in ordered)
    if not ordered:
        return None
    return ",".join(f"{row[0]}={row[1]}" for row in ordered)


def _cell_matches(persona: str, label: str, actual: str | None, expected: str | None) -> bool:
    if actual == expected:
        return True
    if (persona, label) not in TRUNCATED_HASH_CELLS or actual is None or expected is None:
        return False
    return "," not in actual and len(actual) > len(expected) and actual.startswith(expected)


def _expected_denial(cell: str) -> tuple[str, str]:
    body = cell.removeprefix("DENIED: ")
    if " on column " in body:
        return "column", body.rstrip(".").rsplit(".", 1)[-1]
    return "object", body.split(",", 1)[0].rsplit(".", 1)[-1]


def _expected_outcome(persona: str, label: str) -> str | None:
    cell = EXPECTED[persona][label]
    if isinstance(cell, str) and cell.startswith("DENIED"):
        return "refused:protected_in_source"
    return cell


def test_expectation_matches_the_measured_sandbox():
    for persona in PERSONAS:
        for label in QUERIES:
            assert EXPECTED[persona][label] == MEASURED[persona]["queries"][label], (persona, label)
        assert EXPECTED[persona][IAM_PROBE] == MEASURED[persona][IAM_PROBE], persona


@requires_sandbox
@pytest.mark.parametrize("persona", PERSONAS)
def test_every_persona_holds_exactly_the_recorded_get_data_permissions(persona_tokens, persona):
    import httpx

    project = os.environ[PROJECT_ENV]
    held = {}
    for path in EXPECTED[persona][IAM_PROBE]:
        dataset, table = path.split("/")
        response = httpx.post(
            f"https://bigquery.googleapis.com/bigquery/v2/projects/{project}/datasets/{dataset}/tables/{table}:testIamPermissions",
            headers={"Authorization": f"Bearer {persona_tokens[persona]}"},
            json={"permissions": ["bigquery.tables.getData"]},
            timeout=60,
        )
        assert response.status_code == 200, (persona, path, response.status_code, response.text[:300])
        held[path] = "yes" if response.json().get("permissions") else "no"
    assert held == EXPECTED[persona][IAM_PROBE]


def test_every_matrix_row_is_run_or_deliberately_not():
    for persona in PERSONAS:
        assert set(EXPECTED[persona]) == set(QUERIES) | set(NOT_RUN_AS_MATRIX_QUERIES), persona
        prose = EXPECTED[persona]["v_employees SELECT * (real)"]
        column, rows = SELECT_STAR_REAL[persona]
        assert f"{rows} row" in prose, (persona, prose)
        assert (column is not None) == prose.startswith("DENIED"), (persona, prose)
        if column is not None:
            assert column in prose, (persona, prose)


def test_the_concurrent_plan_tells_every_persona_pair_apart():
    signatures = {
        persona: tuple(_expected_outcome(persona, label) for label in CONCURRENT_LABELS) for persona in PERSONAS
    }
    for i, left in enumerate(PERSONAS):
        for right in PERSONAS[i + 1 :]:
            assert signatures[left] != signatures[right], (left, right)


@requires_sandbox
@pytest.mark.parametrize(("persona", "label"), MATRIX, ids=[f"{p}-{label}" for p, label in MATRIX])
def test_every_persona_sees_exactly_what_bigquery_grants_them(sandbox, persona, label):
    sql, shape = QUERIES[label]
    expected = EXPECTED[persona][label]

    if isinstance(expected, str) and expected.startswith("DENIED"):
        kind, name = _expected_denial(expected)
        with pytest.raises(SourceAccessRefusal) as refused:
            _run(sandbox, persona, sql)
        assert refused.value.reason == "protected_in_source", refused.value.to_detail()
        detail = refused.value.to_detail()
        if kind == "column":
            assert name in detail.get("columns", []), detail
        else:
            assert name in str(detail.get("object", "")), detail
    else:
        result = _run(sandbox, persona, sql)
        actual = _render(shape, result.rows)
        assert _cell_matches(persona, label, actual, expected), (persona, label, actual, expected)

    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


@requires_sandbox
@pytest.mark.parametrize("persona", PERSONAS)
def test_select_star_names_the_protected_column_and_except_reads(sandbox, persona):
    column, rows = SELECT_STAR_REAL[persona]

    if column is None:
        assert len(_run(sandbox, persona, "SELECT * FROM v_employees").rows) == rows
    else:
        with pytest.raises(SourceAccessRefusal) as refused:
            _run(sandbox, persona, "SELECT * FROM v_employees")
        detail = refused.value.to_detail()
        assert detail["reason"] == "protected_in_source"
        assert column in detail["columns"]
        result = _run(sandbox, persona, "SELECT * EXCEPT (salary, ssn) FROM v_employees")
        assert len(result.rows) == rows

    assert sandbox.service.calls == []


def _run_concurrent_plan(sandbox, monkeypatch) -> tuple[list[tuple[str, str, str | None]], list[tuple[str, str]]]:
    import connectors.bigquery.delegated as sa_bq

    real_runner = sa_bq.run_user_query_to_arrow
    asking = threading.local()
    executed_as: list[tuple[str, str]] = []
    guard = threading.Lock()

    def _recording_runner(bq, sql, **kwargs):
        with guard:
            executed_as.append((asking.user_id, bq.user_id))
        return real_runner(bq, sql, **kwargs)

    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", _recording_runner)
    plan = [
        (PERSONAS[i % len(PERSONAS)], CONCURRENT_LABELS[(i // len(PERSONAS)) % len(CONCURRENT_LABELS)])
        for i in range(60)
    ]

    def _one(item: tuple[str, str]) -> tuple[str, str, str | None]:
        persona, label = item
        sql, shape = QUERIES[label]
        asking.user_id = sandbox.users[persona]["id"]
        try:
            outcome = _render(shape, _run(sandbox, persona, sql).rows)
        except SourceAccessRefusal as refused:
            outcome = f"refused:{refused.reason}"
        return persona, label, outcome

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_one, plan))
    return outcomes, executed_as


def _assert_isolated(sandbox, outcomes, executed_as) -> None:
    crossed = [
        (persona, label, outcome)
        for persona, label, outcome in outcomes
        if outcome != _expected_outcome(persona, label)
    ]
    assert len(outcomes) == 60
    assert {label for _p, label, _o in outcomes} == set(CONCURRENT_LABELS)
    assert crossed == []
    assert len(executed_as) == 60
    assert [(asker, ran_as) for asker, ran_as in executed_as if asker != ran_as] == []
    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


def test_concurrent_plan_logic_with_a_refusing_executor(offline_sandbox, monkeypatch):
    outcomes, executed_as = _run_concurrent_plan(offline_sandbox, monkeypatch)

    _assert_isolated(offline_sandbox, outcomes, executed_as)
    refused_personas = {persona for persona, _l, outcome in outcomes if outcome == "refused:protected_in_source"}
    assert refused_personas == {"analyst", "hr", "finance", "none"}


@requires_sandbox
def test_concurrent_personas_never_see_each_others_rows(sandbox, monkeypatch):
    outcomes, executed_as = _run_concurrent_plan(sandbox, monkeypatch)

    _assert_isolated(sandbox, outcomes, executed_as)


@requires_sandbox
def test_expired_credential_refuses_without_the_service_identity(sandbox):
    user_id = sandbox.users["hr"]["id"]
    assert sandbox.store.mark_expired("bigquery", user_id)

    with pytest.raises(SourceAccessRefusal) as refused:
        _run(sandbox, "hr", "SELECT COUNT(*) FROM v_employees")

    detail = refused.value.to_detail()
    assert detail["reason"] == "credential_expired"
    assert detail["connect_url"].endswith("/api/source-credentials/bigquery/connect")
    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


def test_persona_tokens_are_minted_with_the_production_read_only_scope(monkeypatch):
    import httpx

    commands: list[list[str]] = []
    posts: list[dict] = []

    def _run(cmd, **kwargs):
        commands.append(cmd)
        return SimpleNamespace(returncode=0, stdout="controller-token\n", stderr="")

    def _post(url, *, headers, json, timeout):
        posts.append({"url": url, "headers": headers, "json": json})
        return httpx.Response(200, json={"accessToken": "persona-token"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(subprocess, "run", _run)
    monkeypatch.setattr(httpx, "post", _post)

    assert _mint_token("analyst", "sandbox-project") == "persona-token"
    assert commands == [["gcloud", "auth", "print-access-token"]]
    [post] = posts
    assert post["url"].endswith(
        "/serviceAccounts/agnes-t-analyst@sandbox-project.iam.gserviceaccount.com:generateAccessToken"
    )
    assert post["json"]["scope"] == ["https://www.googleapis.com/auth/cloud-platform.read-only"]
    assert post["headers"]["Authorization"] == "Bearer controller-token"


SERVICE_CONNECTION = "bq-service"
PASSTHROUGH_CONNECTION = "bq-passthrough"


class _RecordingServiceAccess:
    def __init__(self, project: str, token: str) -> None:
        from connectors.bigquery.access import BqAccess, BqProjects

        self.calls: list[str] = []
        self._inner = BqAccess(BqProjects(billing=project, data=project), client_factory=self._client)
        self._token = token
        self.projects = self._inner.projects

    def _client(self, projects):
        from google.cloud import bigquery
        from google.oauth2.credentials import Credentials

        location = os.environ.get(LOCATION_ENV) or DEFAULT_LOCATION
        return bigquery.Client(project=projects.billing, credentials=Credentials(token=self._token), location=location)

    def client(self):
        self.calls.append("client")
        return self._inner.client()

    def duckdb_session(self):
        self.calls.append("duckdb_session")
        raise AssertionError("the service DuckDB BigQuery session is not part of this sandbox")


def _store_connection(connection_id: str, mode: str, project: str, *, default: bool) -> None:
    from src.repositories import source_connections_repo

    repo = source_connections_repo()
    config = {"project": project, "enforcement_mode": mode}
    if repo.get(connection_id) is None:
        repo.create(id=connection_id, name=connection_id, source_type="bigquery", config=config, is_default=default)
    else:
        repo.update(connection_id, config=config)


def _prepare_split(monkeypatch, project: str, tokens: dict[str, str], service_token: str, *, default_mode: str):
    import connectors.bigquery.delegated as sa_bq

    prepared = _prepare_sandbox(monkeypatch, project, tokens)
    _store_connection("bq-mode", default_mode, project, default=True)
    _store_connection(SERVICE_CONNECTION, "service", project, default=False)
    _store_connection(PASSTHROUGH_CONNECTION, "passthrough", project, default=False)
    service = _RecordingServiceAccess(project, service_token)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: service)
    persona_jobs: list[str] = []
    real_runner = sa_bq.run_user_query_to_arrow

    def _recording_runner(bq, sql, **kwargs):
        persona_jobs.append(bq.user_id)
        return real_runner(bq, sql, **kwargs)

    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", _recording_runner)
    prepared.service = service
    prepared.persona_jobs = persona_jobs
    return prepared


@pytest.fixture(scope="module")
def service_token() -> str:
    return _mint_token(SERVICE_PERSONA, os.environ[PROJECT_ENV], SERVICE_SCOPE)


@pytest.fixture
def split_sandbox(seeded_app, monkeypatch, persona_tokens, service_token):
    from src.source_access import credentials

    yield lambda mode: _prepare_split(
        monkeypatch, os.environ[PROJECT_ENV], persona_tokens, service_token, default_mode=mode
    )
    credentials.reset_for_tests()


TABLE_NOT_IN_STACK = "table_not_in_stack"
MALFORMED_SQL = "malformed_sql"


def _refusal_of(sandbox, persona: str, sql: str) -> dict:
    from fastapi import HTTPException

    try:
        _run(sandbox, persona, sql)
    except SourceAccessRefusal as refused:
        return {**refused.to_detail(), "status": refused.status_code}
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            return {**exc.detail, "status": exc.status_code}
        reason = None
        if "is not in your stack" in str(exc.detail):
            reason = TABLE_NOT_IN_STACK
        elif str(exc.detail).startswith("Malformed SQL:"):
            reason = MALFORMED_SQL
        return {"reason": reason, "detail": exc.detail, "status": exc.status_code}
    raise AssertionError(f"{sql!r} ran for {persona}")


def _assert_refused_before_any_read(sandbox, detail: dict, reasons: set[str]) -> None:
    assert detail["status"] >= 400, detail
    assert detail["reason"] in reasons, detail
    assert sandbox.persona_jobs == []
    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


@requires_sandbox
def test_a_statement_mixing_modes_is_refused_before_anything_runs(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})

    detail = _refusal_of(sandbox, "hr", "SELECT e.id, o.region FROM v_employees e CROSS JOIN v_orders o LIMIT 1")

    assert detail["reason"] == "mixed_enforcement_unsupported", detail
    assert detail["passthrough_tables"] == ["v_employees"]
    assert detail["service_tables"] == ["v_orders"]
    assert sandbox.persona_jobs == []
    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


@requires_sandbox
@pytest.mark.parametrize("persona", PERSONAS)
def test_a_passthrough_table_under_a_service_default_reads_as_the_person(split_sandbox, persona):
    sandbox = split_sandbox("service")
    _register_tables(pins={"v_employees": PASSTHROUGH_CONNECTION})
    sql, shape = QUERIES["v_employees id,name,dept"]

    actual = _render(shape, _run(sandbox, persona, sql).rows)

    assert actual == EXPECTED[persona]["v_employees id,name,dept"]
    assert sandbox.persona_jobs == [sandbox.users[persona]["id"]]
    assert sandbox.service.calls == []
    assert sandbox.analytics.served == []


def _assert_ran_as_service(sandbox, view_path: str) -> None:
    assert sandbox.persona_jobs == []
    assert "client" in sandbox.service.calls
    [served] = sandbox.analytics.served
    assert "bigquery_query" in served
    assert view_path in served


@requires_sandbox
def test_a_service_view_over_an_unregistered_base_table_runs_while_passthrough_exists(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})

    _run(sandbox, "hr", "SELECT region, COUNT(*) AS n FROM v_orders GROUP BY region")

    _assert_ran_as_service(sandbox, f"{sandbox.project}.dv_general.v_orders")


@requires_sandbox
def test_a_service_view_sharing_its_base_table_with_a_passthrough_view_runs(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders_mixed": SERVICE_CONNECTION})

    _run(sandbox, "hr", "SELECT region, COUNT(*) AS n FROM v_orders_mixed GROUP BY region")

    _assert_ran_as_service(sandbox, f"{sandbox.project}.dv_mixed.v_orders_mixed")


@requires_sandbox
@pytest.mark.parametrize(
    "spelling",
    ["`{p}`.dv_general.v_employees", "dv_general.v_employees", "dv_general/**/.`v_employees`"],
)
def test_a_passthrough_view_named_by_its_physical_path_next_to_a_service_view_is_refused(split_sandbox, spelling):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    path = spelling.format(p=sandbox.project)

    detail = _refusal_of(sandbox, "hr", f"SELECT o.region FROM v_orders o CROSS JOIN {path} e LIMIT 1")

    assert detail["reason"] == "mixed_enforcement_unsupported", detail
    assert detail["passthrough_tables"] == ["v_employees"]
    assert detail["service_tables"] == ["v_orders"]
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


@requires_sandbox
def test_a_service_view_runs_once_its_base_table_is_a_registered_service_table(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(
        {**TABLES, "sales_orders": ("src_sales", "orders")},
        pins={"v_orders": SERVICE_CONNECTION, "sales_orders": SERVICE_CONNECTION},
    )

    _run(sandbox, "hr", "SELECT region, COUNT(*) AS n FROM v_orders GROUP BY region")

    _assert_ran_as_service(sandbox, f"{sandbox.project}.dv_general.v_orders")


@requires_sandbox
def test_a_service_view_over_a_passthrough_base_table_is_refused(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_employees": SERVICE_CONNECTION})

    detail = _refusal_of(sandbox, "shared", "SELECT COUNT(*) AS n FROM v_employees")

    assert detail["reason"] == "mixed_enforcement_unsupported", detail
    assert detail["passthrough_tables"] == ["hr_employees"]
    assert detail["service_tables"] == ["v_employees"]
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


@requires_sandbox
def test_the_dry_run_finds_a_passthrough_base_table_behind_a_service_view_named_alone(split_sandbox, monkeypatch):
    from connectors.bigquery import access

    looked_up: list[tuple[str, str, str]] = []
    real_lookup = access.bq_object_type

    def _recording_lookup(bq, project, dataset, table):
        looked_up.append((project, dataset, table))
        return real_lookup(bq, project, dataset, table)

    monkeypatch.setattr(access, "bq_object_type", _recording_lookup)
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_salaries": SERVICE_CONNECTION})

    detail = _refusal_of(sandbox, "shared", "SELECT COUNT(*) AS n FROM v_salaries")

    assert detail["reason"] == "mixed_enforcement_unsupported", detail
    assert detail["passthrough_tables"] == ["hr_employees"]
    assert detail["service_tables"] == ["v_salaries"]
    assert (sandbox.project, "src_hr", "employees") in looked_up
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


@requires_sandbox
@pytest.mark.parametrize("default_mode", ["passthrough", "service"])
def test_a_wildcard_reference_is_refused_as_an_unregistered_path(split_sandbox, default_mode):
    sandbox = split_sandbox(default_mode)
    _register_tables(
        {**TABLES, "sales_orders": ("src_sales", "orders")},
        pins={"v_orders": SERVICE_CONNECTION, "sales_orders": SERVICE_CONNECTION},
    )

    detail = _refusal_of(sandbox, "shared", f"SELECT COUNT(*) AS n FROM `{sandbox.project}.src_hr.employ*`")

    assert detail["reason"] == "bq_path_not_registered", detail
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


@requires_sandbox
@pytest.mark.parametrize(
    "spelling",
    [
        "`dv_general.v_employees@-600000`",
        "dv_general.`v_employees@0`",
        "`{p}.dv_general.v_employees@-3600000--600000`",
    ],
)
def test_a_decorated_passthrough_name_next_to_a_service_view_is_refused(split_sandbox, spelling):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    path = spelling.format(p=sandbox.project)

    detail = _refusal_of(sandbox, "hr", f"SELECT o.region FROM v_orders o CROSS JOIN {path} e LIMIT 1")

    assert detail["reason"] in {"passthrough_path_unsupported", "bq_path_not_registered", MALFORMED_SQL}, detail
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


@requires_sandbox
def test_a_sample_of_a_service_view_over_a_passthrough_base_table_is_refused_like_a_query(split_sandbox):
    from app.api.v2_sample import build_sample
    from src.db import get_system_db

    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_salaries": SERVICE_CONNECTION})
    query_detail = _refusal_of(sandbox, "shared", "SELECT COUNT(*) AS n FROM v_salaries")

    conn = get_system_db()
    try:
        with pytest.raises(SourceAccessRefusal) as refused:
            build_sample(conn, sandbox.users["shared"], "bq.dv_mixed.v_salaries", n=1, bq=sandbox.service)
    finally:
        conn.close()

    sample_detail = refused.value.to_detail()
    assert sample_detail["reason"] == query_detail["reason"] == "mixed_enforcement_unsupported", sample_detail
    assert sample_detail["passthrough_tables"] == query_detail["passthrough_tables"] == ["hr_employees"]
    assert sandbox.persona_jobs == []


@pytest.fixture(scope="module")
def project_number() -> str:
    done = subprocess.run(
        ["gcloud", "projects", "describe", os.environ[PROJECT_ENV], "--format=value(projectNumber)"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    number = done.stdout.strip()
    if done.returncode != 0 or not number.isdigit():
        pytest.fail(f"could not read the sandbox project number: {done.stderr.strip()[-500:]}", pytrace=False)
    return number


def _service_dry_run_tables(sandbox, sql: str) -> set[tuple[str, str, str]]:
    from google.cloud import bigquery

    job = sandbox.service.client().query(sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False))
    return {(t.project, t.dataset_id, t.table_id) for t in job.referenced_tables or []}


@requires_sandbox
@pytest.mark.parametrize(
    "spelling",
    ["`{n}`.dv_general.v_employees", "`{n}.dv_general`.v_employees", "`{n}.dv_general.v_employees`"],
)
def test_a_project_number_naming_a_passthrough_view_is_refused(split_sandbox, project_number, spelling):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    path = spelling.format(n=project_number)
    reads = _service_dry_run_tables(sandbox, f"SELECT COUNT(*) FROM {path}")
    assert (sandbox.project, "src_hr", "employees") in reads
    sandbox.service.calls.clear()

    detail = _refusal_of(sandbox, "hr", f"SELECT o.region FROM v_orders o CROSS JOIN {path} e LIMIT 1")

    _assert_refused_before_any_read(
        sandbox,
        detail,
        {"passthrough_path_unsupported", "bq_path_cross_project", "mixed_enforcement_unsupported"},
    )
    if detail["reason"] == "mixed_enforcement_unsupported":
        assert detail["passthrough_tables"] == ["v_employees"], detail


@requires_sandbox
@pytest.mark.parametrize("join", [", ", " CROSS JOIN "])
def test_a_backticked_path_shadowed_by_an_alias_is_still_read_as_a_table(split_sandbox, join):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    reads = _service_dry_run_tables(
        sandbox, f"SELECT 1 FROM `{sandbox.project}.dv_general.v_orders` AS dv_general{join}`dv_general.v_employees`"
    )
    assert (sandbox.project, "src_hr", "employees") in reads
    sandbox.service.calls.clear()

    detail = _refusal_of(sandbox, "hr", f"SELECT 1 AS n FROM v_orders AS dv_general{join}`dv_general.v_employees`")

    assert detail["reason"] == "mixed_enforcement_unsupported", detail
    assert detail["passthrough_tables"] == ["v_employees"]
    assert sandbox.persona_jobs == []
    assert sandbox.analytics.served == []


def _non_admin_reader_of(table_id: str) -> dict:
    from src.db import get_system_db
    from src.repositories import users_repo
    from tests.conftest import grant_table_via_package

    users_repo().create(id="e2e_reader", email="reader@personas.example.com", name="reader")
    conn = get_system_db()
    try:
        grant_table_via_package(conn, table_id, "e2e_reader", group_name="e2e-readers")
    finally:
        conn.close()
    return users_repo().get_by_id("e2e_reader")


@requires_sandbox
def test_a_non_admin_reads_a_service_view_by_its_catalog_name(split_sandbox):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    sandbox.users["reader"] = _non_admin_reader_of("bq.dv_general.v_orders")

    _run(sandbox, "reader", "SELECT region, COUNT(*) AS n FROM v_orders GROUP BY region")

    _assert_ran_as_service(sandbox, f"{sandbox.project}.dv_general.v_orders")


@requires_sandbox
@pytest.mark.parametrize(
    "tail",
    [
        "CROSS JOIN dv_mixed.v_salaries s",
        "CROSS JOIN `dv_general.v_employees` e",
        "CROSS JOIN `{p}.dv_general.v_orders` x",
        "CROSS JOIN {p}.src_hr.employees h",
    ],
)
def test_a_non_admin_naming_a_bigquery_path_on_the_service_path_is_refused(split_sandbox, tail):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    sandbox.users["reader"] = _non_admin_reader_of("bq.dv_general.v_orders")

    detail = _refusal_of(sandbox, "reader", f"SELECT o.region FROM v_orders o {tail.format(p=sandbox.project)} LIMIT 1")

    _assert_refused_before_any_read(
        sandbox, detail, {"passthrough_path_unsupported", "bq_path_access_denied", TABLE_NOT_IN_STACK}
    )


@requires_sandbox
@pytest.mark.parametrize("persona", ["hr", "reader"])
def test_a_with_clause_before_pipe_syntax_is_refused_on_the_service_path(split_sandbox, persona):
    sandbox = split_sandbox("passthrough")
    _register_tables(pins={"v_orders": SERVICE_CONNECTION})
    sandbox.users["reader"] = _non_admin_reader_of("bq.dv_general.v_orders")
    reads = _service_dry_run_tables(sandbox, "WITH q AS (SELECT 1 AS a) FROM dv_general.v_employees |> SELECT *")
    assert (sandbox.project, "src_hr", "employees") in reads
    sandbox.service.calls.clear()

    detail = _refusal_of(
        sandbox, persona, "WITH q AS (SELECT region FROM v_orders) FROM dv_general.v_employees |> SELECT *"
    )

    _assert_refused_before_any_read(
        sandbox, detail, {"passthrough_path_unsupported", "mixed_enforcement_unsupported", TABLE_NOT_IN_STACK}
    )
    if detail["reason"] == "passthrough_path_unsupported":
        assert "pipe syntax is not supported" in detail["hint"].lower()
