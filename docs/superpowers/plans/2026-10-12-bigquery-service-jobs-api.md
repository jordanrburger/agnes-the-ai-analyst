# BigQuery service push-down through the jobs API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the per-request BigQuery extension cost from `POST /api/query` (`LOAD bigquery` + `ATTACH` + `CREATE SECRET`, ~0.5 s on every query, local ones included) and the per-call construction of `bigquery.Client`, while keeping the dry-run, which is the service-identity reference oracle.

**Architecture:** A service-identity push-down (`did_rewrite=True`, no policy, no passthrough) runs the plan's `inner_sql` through `connectors.bigquery.access.run_bq_query_to_arrow` with `maximum_bytes_billed` set to the scan cap, exactly the shape the passthrough and policied paths already use, instead of `analytics.execute("SELECT * FROM bigquery_query(...)")` through the DuckDB extension. The read-only analytics handle the query route opens no longer attaches remote catalogs up front; the two paths that still execute on DuckDB with remote catalogs (a statement the plan could not push down, and the parse-error fallback) attach them on demand. `BqAccess.client()` memoizes the `bigquery.Client` it builds.

**Tech Stack:** Python 3.13, FastAPI, DuckDB 1.5.2, google-cloud-bigquery, pyarrow.

**Spec:** The investigation and measurements in [PR #4230](https://github.com/keboola/agnes-the-ai-analyst/pull/4230) (the profile after the private-instance fix: 43 % statement, 15 % `LOAD bigquery`, 19 % Postgres) and the dry-run analysis in `src/source_access/bq_references.py` (`service_dry_run` memoizes the dry run per statement inside `statement_scope()`; `assert_service_statement` reads that memo to learn which physical tables the statement names before anything runs under the service identity).

## Global Constraints

- The dry-run stays. `bq_references.assert_service_statement` relies on its `referenced_tables` to refuse a statement BEFORE it runs under the service identity; a job-first design would let the service account read an ungranted table and only then refuse. Nothing in this plan removes or reorders it.
- No new configuration value, environment variable or switch. The cap is the existing `data_source.bigquery.bq_max_scan_bytes` (`_default_remote_query_cap_bytes()`); `0` disables it, in which case the job carries no `maximum_bytes_billed`.
- No comments in added lines; the why lives in this plan and the PR description.
- DuckDB app-state backend is frozen; nothing here touches repositories.
- The passthrough path (`_run_passthrough_select`), the policied path (`_execute_policied_remote_bq`), Databricks and the ATTACH-catalog path keep their behaviour; only the service push-down branch changes engine.
- Every other caller of `get_analytics_db_readonly()` keeps the eager remote attach (`attach_remote=True` default).

## Review Focus

- A statement whose job BigQuery refuses with `bytesBilledLimitExceeded` must answer 400 `remote_scan_too_large` with the same `tables`/`view_targets`/`suggestion` shape the dry-run cap check produces, never a 502. (Task 3 test.)
- A statement the plan could not push down (`did_rewrite=False`, e.g. a `bq.` catalog path) must still run, which needs the remote catalogs attached on demand before `analytics.execute`. (Task 4 test.)
- A BigQuery job timeout must still surface as the existing `BqQueryTimeout` handling, not as a generic 502. (Covered by `run_bq_query_to_arrow`'s existing timeout code; Task 3 keeps passing `timeout_s`.)
- `bytes_scanned` in the response and the quota bookkeeping must come from the job (`total_bytes_processed`), with `bytes_scanned_basis="job"`; when BigQuery withholds statistics (`None`), the quota is not charged and the response carries `None`, as the passthrough path does today. (Task 3 test.)
- A cached `bigquery.Client` must be dropped by `get_bq_access.cache_clear()` (the overlay-reset hook), so a saved connection change still takes effect without a restart. (Task 1 test.)

---

### Task 1: Memoize the BigQuery client on `BqAccess`

**Files:**
- Modify: `connectors/bigquery/access.py:898-920` (`BqAccess.__init__`, `BqAccess.client`)
- Test: `tests/test_bq_access_client_cache.py` (new, two tests)

**Interfaces:**
- Produces: `BqAccess.client()` returns the same object on every call for one `BqAccess`; `get_bq_access.cache_clear()` (existing) yields a fresh `BqAccess`, hence a fresh client.

- [ ] **Step 1: Write the failing test**

```python
from connectors.bigquery.access import BqAccess, BqProjects


def test_client_is_built_once_per_access_object():
    built = []

    def factory(projects):
        built.append(projects)
        return object()

    bq = BqAccess(BqProjects(billing="b", data="d"), client_factory=factory)
    assert bq.client() is bq.client()
    assert len(built) == 1


def test_a_factory_failure_is_not_cached():
    attempts = []

    def factory(projects):
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("no credentials yet")
        return object()

    bq = BqAccess(BqProjects(billing="b", data="d"), client_factory=factory)
    try:
        bq.client()
    except RuntimeError:
        pass
    assert bq.client() is bq.client()
    assert len(attempts) == 2
```

- [ ] **Step 2: Run it to verify it fails**

Run: `python -m pytest tests/test_bq_access_client_cache.py -q`
Expected: the first test fails (`len(built) == 2`).

- [ ] **Step 3: Implement**

```python
    def __init__(self, projects, *, client_factory=None, duckdb_session_factory=None):
        self._projects = projects
        self._client_factory = client_factory or _default_client_factory
        self._duckdb_session_factory = duckdb_session_factory or _default_duckdb_session_factory
        self._client = None
        self._client_lock = threading.Lock()

    def client(self):
        with self._client_lock:
            if self._client is None:
                self._client = self._client_factory(self._projects)
            return self._client
```

`import threading` at the top of the module.

- [ ] **Step 4: Run the tests**

Run: `python -m pytest tests/test_bq_access_client_cache.py tests/test_bq_access.py -q` (plus whichever existing file constructs `BqAccess(..., client_factory=...)`: `grep -rl "client_factory=" tests | head`).
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add connectors/bigquery/access.py tests/test_bq_access_client_cache.py
git commit -m "Build the BigQuery client once per access object"
```

### Task 2: `run_bq_query_to_arrow` accepts `max_bytes_billed`

**Files:**
- Modify: `connectors/bigquery/access.py:280-345`

**Interfaces:**
- Produces: `run_bq_query_to_arrow(bq, sql, *, labels=None, query_parameters=None, timeout_s=None, max_bytes_billed=None) -> tuple[pa.Table, dict]`.

- [ ] **Step 1: Implement** (no new test; Task 3's test asserts the value reaches the job config)

In the signature add `max_bytes_billed: int | None = None`; after `job_config = bigquery.QueryJobConfig(...)` add:

```python
    if max_bytes_billed is not None:
        job_config.maximum_bytes_billed = int(max_bytes_billed)
```

- [ ] **Step 2: Run the existing tests of the helper**

Run: `python -m pytest $(grep -rl run_bq_query_to_arrow tests | tr '\n' ' ') -q`
Expected: PASS.

- [ ] **Step 3: Commit**

```bash
git add connectors/bigquery/access.py
git commit -m "Let the service query helper cap bytes billed"
```

### Task 3: Service push-down through the jobs API

**Files:**
- Modify: `app/api/query.py` — the `did_rewrite` branch of `run_catalog_query` (around lines 2457-2500), the byte accounting (around 2512-2545), new helper `_run_service_pushdown` next to `_run_passthrough_select` (around 5385)
- Test: extend `tests/source_access/test_service_bq_references.py` (its `mixed` / `with_passthrough_view` fixtures drive a rewritten statement with a fake service client)

**Interfaces:**
- Consumes: `run_bq_query_to_arrow(..., max_bytes_billed=...)` (Task 2), `_arrow_table_to_rows(table, limit)`, `_passthrough_bq_failure`'s shape for the cap error, `_default_remote_query_cap_bytes()`, `job_labels_for(user, "query")`, `_remaining_deadline`.
- Produces: `_run_service_pushdown(inner_sql: str, user, *, dry_run_set: list, outer_limit: int, timeout_s: float | None) -> tuple[pa.Table, dict]`.

- [ ] **Step 1: Write the failing test**

Drive a statement that the plan rewrites (`SELECT x FROM <remote view> LIMIT 1` with the fixture's registered BigQuery row) with `get_bq_access` overridden by a `BqAccess` whose `client_factory` returns a fake client. The fake records `client.query(sql, job_config=...)` calls, returns a job whose `.to_arrow()` yields a one-row table and whose `total_bytes_processed == 123`. Assert:

```python
    assert response.status_code == 200
    body = response.json()
    assert body["bytes_scanned"] == 123 and body["bytes_scanned_basis"] == "job"
    job_config = fake_client.calls[-1]["job_config"]
    assert job_config.maximum_bytes_billed == 5_368_709_120
    assert "LIMIT 2" in fake_client.calls[-1]["sql"]
```

Second case: the fake raises `google.api_core.exceptions.BadRequest` carrying reason `bytesBilledLimitExceeded` → `status_code == 400` and `detail["reason"] == "remote_scan_too_large"`.

Third case: `total_bytes_processed = None` → `bytes_scanned is None`, and the quota tracker's `record_bytes` is not called (monkeypatch `_build_quota_tracker`).

- [ ] **Step 2: Run to verify they fail**

Run: `python -m pytest tests/source_access/test_service_bq_references.py -q -k service_path`
Expected: FAIL — the fake client's `query` is never called with the final SQL because execution still goes through `analytics.execute`.

- [ ] **Step 3: Implement the helper**

```python
def _run_service_pushdown(inner_sql: str, user, *, dry_run_set: list, outer_limit: int, timeout_s: float | None):
    from connectors.bigquery import delegated as _sa_bq

    bq = get_bq_access()
    cap_bytes = _default_remote_query_cap_bytes()
    bq_sql = f"SELECT * FROM ({terminate_subquery_body(inner_sql)}) AS _bqq_outer LIMIT {int(outer_limit)}"
    try:
        return run_bq_query_to_arrow(
            bq,
            bq_sql,
            labels=job_labels_for(user, "query"),
            timeout_s=timeout_s,
            max_bytes_billed=cap_bytes if cap_bytes > 0 else None,
        )
    except BqQueryTimeout:
        raise
    except BqAccessError as exc:
        if _sa_bq.is_bytes_billed_limit_exceeded(exc):
            raise HTTPException(
                status_code=400,
                detail={
                    "reason": "remote_scan_too_large",
                    "scan_bytes": sum(b for _, _, b in dry_run_set) or None,
                    "limit_bytes": cap_bytes,
                    "tables": [f"{b}.{t}" for b, t, _ in dry_run_set],
                    "view_targets": _view_targets_in(dry_run_set),
                    "suggestion": _PASSTHROUGH_SCAN_SUGGESTION,
                },
            ) from exc
        if exc.kind == "bq_bad_request" and _looks_like_bq_rewrite_parse_error(exc):
            raise
        raise HTTPException(
            status_code=400 if exc.kind == "bq_bad_request" else 502,
            detail={"kind": exc.kind, "message": exc.message, **(exc.details or {})},
        ) from exc
```

`translate_bq_error` keeps the original exception chained, so `is_bytes_billed_limit_exceeded` (which walks `__cause__`) sees BigQuery's reason. `BqQueryTimeout` and `BqAccessError` are already imported in `app/api/query.py` (check with `grep -n "BqQueryTimeout\|BqAccessError" app/api/query.py | head -3`; import from `connectors.bigquery.access` if not).

- [ ] **Step 4: Switch the branch**

Replace, in the `else:` arm after the policied branch:

```python
                    if did_rewrite:
                        _assert_service_bigquery_statement(user, _inner_sql)
                        execution_sql = f"SELECT * FROM ({terminate_subquery_body(execution_sql)}) AS _bqq_outer LIMIT {int(request.limit) + 1}"
                        _executed_engine = "bigquery"
                        logger.info(...)
                    else:
                        local_gate.enforce()
                        ...
                    if policied_table_ids:
                        assert_policied_reads_unique(analytics, policied_table_ids, user)
                    try:
                        if policy_params:
                            result = analytics.execute(execution_sql, policy_params).fetchmany(request.limit + 1)
                        else:
                            result = analytics.execute(execution_sql).fetchmany(request.limit + 1)
                    except Exception as exc:
                        if did_rewrite and _looks_like_bq_rewrite_parse_error(exc):
                            ... fallback ...
```

with a structure where the rewritten case first tries the jobs API:

```python
                    if did_rewrite:
                        _assert_service_bigquery_statement(user, _inner_sql)
                        _executed_engine = "bigquery"
                        try:
                            table, _bq_job_info = _run_service_pushdown(
                                _inner_sql,
                                user,
                                dry_run_set=dry_run_set,
                                outer_limit=request.limit + 1,
                                timeout_s=_remaining_deadline(timeout_s, _t0),
                            )
                        except BqAccessError as exc:
                            local_gate.enforce()
                            logger.warning("query_rewrite_fallback: user_id=%s — BigQuery rejected the pushed-down statement (%s); retrying via ATTACH-catalog path", user_id, exc.kind)
                            attach_remote_catalogs(analytics)
                            _executed_engine = "duckdb"
                            table = None
                        if table is not None:
                            columns, rows, truncated = _arrow_table_to_rows(table, request.limit)
                    if table is None:
                        ... the existing ATTACH-catalog execution of `policy_rewritten_sql` (unchanged), preceded by `attach_remote_catalogs(analytics)` in the non-rewritten case too ...
```

Keep the existing DuckDB execution block for the non-rewritten statement and the fallback; the only removed lines are the `execution_sql = "SELECT * FROM (...) AS _bqq_outer LIMIT ..."` wrap and the `_looks_like_bq_rewrite_parse_error` branch inside the DuckDB `except` (the fallback now happens before, on the `BqAccessError`). `table = None` is initialised next to `_bq_job_info: dict = {}` (line 2155).

Byte accounting (around line 2512): the service push-down now has a job, so:

```python
            if dry_run_set:
                if _passthrough is not None or _bq_job_info:
                    total_bq_bytes = _bq_job_info.get("bytes_scanned")
                else:
                    total_bq_bytes = sum(b for _, _, b in dry_run_set)
```

and the response basis (around 2535):

```python
        if _passthrough is not None or _bq_job_info:
            _bytes_scanned = _bq_job_info.get("bytes_scanned")
            _bytes_basis = "job"
        else:
            _bytes_scanned = sum(b for _, _, b in _dry_run_set) if _dry_run_set else _dbx_bytes
            _bytes_basis = "dry_run" if _bytes_scanned is not None else None
```

The audit tail (around 2598) already records `bq_job_id`/`bytes_billed` when `_passthrough is not None`; extend the condition to `if _bq_job_info:` for both `bq_job_id` and `bytes_billed`, keeping `credential = "delegated"` only for the passthrough case.

- [ ] **Step 5: Run the tests**

Run: `python -m pytest tests/test_bq_cost_guardrail.py tests/test_remote_query.py tests/source_access tests/sql_gate tests/test_query_bigquery_query_blocked.py tests/test_sql_gate_disagreement.py -q -n 3`
Expected: PASS; a test that asserted `analytics.execute` receives `bigquery_query(` SQL for a service push-down is updated to assert the jobs-API call instead (the use case, "the statement reaches BigQuery once with an outer LIMIT", still holds).

- [ ] **Step 6: Commit**

```bash
git add app/api/query.py tests/source_access/test_service_bq_references.py
git commit -m "Run the service push-down through the BigQuery jobs API"
```

### Task 4: Remote catalogs attach on demand on the query route

**Files:**
- Modify: `src/db.py:3520-3620` (`get_analytics_db_readonly`), new `attach_remote_catalogs`
- Modify: `app/api/query.py:2106` (`analytics = get_analytics_db_readonly(attach_remote=False)`), the two DuckDB execution sites from Task 3 (`attach_remote_catalogs(analytics)` before `analytics.execute`)
- Test: extend `tests/test_analytics_db_singleton.py::TestReadonlyHandlesArePrivate`

**Interfaces:**
- Produces: `get_analytics_db_readonly(*, attach_remote: bool = True)`; `attach_remote_catalogs(conn) -> None` (idempotent: a second call on the same handle is a no-op because `_reattach_remote_extensions` skips aliases already attached).

- [ ] **Step 1: Write the failing test**

```python
    def test_remote_catalogs_attach_only_on_demand(self, monkeypatch):
        import src.db as db_mod

        calls = []
        monkeypatch.setattr(db_mod, "_reattach_remote_extensions", lambda conn, extracts_dir, **kw: calls.append(1) or False)
        eager = db_mod.get_analytics_db_readonly()
        lazy = db_mod.get_analytics_db_readonly(attach_remote=False)
        assert calls == [1]
        db_mod.attach_remote_catalogs(lazy)
        assert calls == [1, 1]
        eager.close()
        lazy.close()
```

- [ ] **Step 2: Run to verify it fails**

Run: `python -m pytest tests/test_analytics_db_singleton.py -q -k on_demand`
Expected: FAIL with `TypeError: unexpected keyword argument 'attach_remote'`.

- [ ] **Step 3: Implement**

In `get_analytics_db_readonly(*, attach_remote: bool = True)`, replace the block

```python
    bigquery_posture = _bigquery_read_posture() if (extracts_dir / "bigquery").is_dir() else None
    _reattach_remote_extensions(conn, extracts_dir, service_bigquery=None if bigquery_posture is None else bigquery_posture.service_attach)
```

with

```python
    bigquery_posture = _bigquery_read_posture() if (extracts_dir / "bigquery").is_dir() else None
    if attach_remote:
        _attach_remote_catalogs(conn, extracts_dir, bigquery_posture)
```

and add

```python
def _attach_remote_catalogs(conn, extracts_dir: Path, bigquery_posture) -> None:
    _reattach_remote_extensions(
        conn,
        extracts_dir,
        service_bigquery=None if bigquery_posture is None else bigquery_posture.service_attach,
    )


def attach_remote_catalogs(conn) -> None:
    extracts_dir = _get_data_dir() / "extracts"
    bigquery_posture = _bigquery_read_posture() if (extracts_dir / "bigquery").is_dir() else None
    _attach_remote_catalogs(conn, extracts_dir, bigquery_posture)
```

`attach_remote_catalogs` is called with the handle the route holds (a raw connection, or the `PassthroughReadGuard` wrapper, whose `execute` delegates); `_reattach_remote_extensions` only calls `conn.execute`.

In `run_catalog_query`: `analytics = get_analytics_db_readonly(attach_remote=False)`; import `attach_remote_catalogs` from `src.db`; call `attach_remote_catalogs(analytics)` immediately before the DuckDB execution in the non-rewritten branch and in the fallback (Task 3 already placed both calls).

- [ ] **Step 4: Run the tests**

Run: `python -m pytest tests/test_analytics_db_singleton.py tests/test_bq_cost_guardrail.py tests/source_access tests/sql_gate tests/test_access_policy_udf.py -q -n 3`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/db.py app/api/query.py tests/test_analytics_db_singleton.py
git commit -m "Attach remote catalogs on the query route only when a statement runs on them"
```

### Task 5: Changelog fragment, verification, PR

**Files:**
- Create: `changelog.d/bigquery-service-pushdown-jobs-api.md`

- [ ] **Step 1: Fragment**

```markdown
### Changed
- A BigQuery query that Agnes runs under its own service identity now goes through the BigQuery jobs API with the scan cap set on the job itself (`maximum_bytes_billed`), carries cost-attribution labels, and reports the bytes the job actually processed (`bytes_scanned_basis: job`) instead of the dry-run estimate. The dry-run still runs first: it is how Agnes learns which tables a statement reads before sending it under the service identity.
- A query no longer loads the BigQuery DuckDB extension and attaches the remote catalogs unless it executes on them; a local query skips that work entirely.
- The BigQuery client is built once per process instead of on every call.
```

- [ ] **Step 2: Verify**

Run: `python3 scripts/verify_syncmap.py`; `python -m pytest tests/ connectors/ --lane smoke -n 4 -q`; the by-path set from Task 3 and Task 4.

- [ ] **Step 3: Push, draft PR, measure on the dev instance** with the same `devbench.sh` and audit probe as PR #4230, then make the PR ready and arm auto-merge + auto-fix.
