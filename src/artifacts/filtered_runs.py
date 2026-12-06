from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from src.artifacts import (
    error_text,
    provenance,
    query_timing,
    reader_filters,
    reader_params,
    result_records,
    row_cap,
    verified_metrics,
)
from src.artifacts.audience import COMPUTE
from src.artifacts.errors import ArtifactError
from src.artifacts.live_data import _LAPSE_TEXT, LiveDataService, _is_authorization_failure
from src.artifacts.queries import Query
from src.job_priority import PERSON_WAITING
from src.semantic.metric_compiler import CompileError
from src.semantic.metric_contract import COMPILER_VERSION
from src.source_access import bq_references

log = logging.getLogger(__name__)

JOB_KIND = "artifacts-filtered-run"

_FAILURE_TTL_S = 60
_LEASE_MARGIN_S = 300


@dataclass(frozen=True)
class Plan:
    query: Query
    empty_keys: tuple[str, ...]
    run_key: str
    principal: str
    budget_user_id: str
    manifest_hash: str
    approval_id: str
    filter_keys: tuple[str, ...]
    used_range: bool
    ttl_s: int
    kind: str = "metric"
    sql: str | None = None
    param_echo: dict[str, Any] | None = None
    param_names: tuple[str, ...] = ()
    run_date: str | None = None


def _entry_key(run_key: str) -> str:
    return f"artfr:{run_key}"


def _lease_name(run_key: str) -> str:
    return f"artfr-lock:{run_key}"


def require_governance() -> None:
    from app.instance_config import get_metric_governance_enabled

    if not get_metric_governance_enabled():
        raise ArtifactError("feature_disabled", 404, "verified numbers are turned off on this instance")


def _now() -> datetime:
    return datetime.now(UTC)


def _error_code(exc: BaseException) -> str | None:
    if isinstance(exc, ArtifactError) and exc.code in (row_cap.CODE, row_cap.BYTES_CODE):
        return exc.code
    return None


class FilteredRuns:
    def __init__(self, live: LiveDataService) -> None:
        self.live = live

    @property
    def cache(self) -> Any:
        return self.live.cache

    @property
    def index(self) -> result_records.ResultIndex:
        return result_records.ResultIndex(self.cache, result_records.FILTERED_INDEX_PREFIX)

    def _limit(self, name: str, default: int) -> int:
        return int(self.live.limits.get(name, default) or 0)

    def _lease_ttl_s(self) -> int:
        return int(self.live.limits.get("query_timeout_s", 60)) + _LEASE_MARGIN_S

    def _queued_ttl_s(self) -> int:
        from app.worker.kinds import _artifacts_refresh_lease_ttl_s

        return _artifacts_refresh_lease_ttl_s() + self._lease_ttl_s()

    def _policy_parts(self, query: Query) -> tuple[dict[str, Any], frozenset[str], dict[str, Any]]:
        from src.repositories import metric_execution_policies_repo

        approval, metric = verified_metrics.load_pinned(query)
        reason = verified_metrics.lapse_reason(query, approval, metric)
        if reason is not None or approval is None:
            raise ArtifactError("metric_lapsed", 409, _LAPSE_TEXT[reason or verified_metrics.APPROVAL_REVOKED])
        policy = metric_execution_policies_repo().get(query.metric_id) or {}
        return approval, frozenset(approval["contract"]["dimensions"]), policy

    def _policy(self, query: Query) -> tuple[dict[str, Any], frozenset[str], bool]:
        approval, contract, policy = self._policy_parts(query)
        allowed = set(contract) & set(policy.get("filterable_dimensions") or []) & set(query.reader_filters)
        return approval, frozenset(allowed), bool(query.reader_time_range and policy.get("reader_time_range"))

    def policy_reasons(self, query: Query) -> dict[str, Any]:
        _approval, contract, policy = self._policy_parts(query)
        owner = set(policy.get("filterable_dimensions") or [])
        opted = set(query.reader_filters)
        reasons: dict[str, str] = {}
        for dim in sorted(contract | opted):
            if dim in contract and dim in owner and dim in opted:
                continue
            if dim not in contract:
                reasons[dim] = "not_a_contract_dimension"
            elif dim not in owner:
                reasons[dim] = "owner_disallowed"
            else:
                reasons[dim] = "entry_not_opted_in"
        range_reason = None
        if not (query.reader_time_range and policy.get("reader_time_range")):
            owner_allows = bool(policy.get("reader_time_range"))
            range_reason = "entry_not_opted_in" if owner_allows else "owner_disallowed"
        return {"reader_filter_reasons": reasons, "reader_time_range_reason": range_reason}

    def _principal(self, artifact: dict, viewer: dict | None) -> tuple[str, str]:
        if (artifact.get("data_mode") or "none") == "shared":
            identity = self.live._identity(artifact)
            return f"shared:{identity['id']}", str(identity["id"])
        if not isinstance(viewer, dict) or not viewer.get("id"):
            raise ArtifactError(
                "principal_not_supported",
                403,
                "this action needs a person's own credential, not an agent or shared-session one",
            )
        generation = int(artifact.get("share_generation") or 0)
        return f"viewer:{viewer['id']}:g{generation}", str(viewer["id"])

    def _gate(self, artifact: dict, viewer: dict | None, http_request: Any = None, *, reader: Any) -> None:
        live = self.live
        mode = artifact.get("data_mode") or "none"
        if mode == "none":
            raise ArtifactError("data_disabled", 409, "this artifact does not have live data")
        if mode == "shared":
            live._require_audience(artifact, reader=reader)
            live._refuse_shared_bigquery_in_passthrough(artifact)
            return
        if not isinstance(viewer, dict):
            raise ArtifactError(
                "principal_not_supported",
                403,
                "this action needs a person's own credential, not an agent or shared-session one",
            )
        live.refuse_view_as_passthrough(artifact, viewer)
        live.require_person_session(artifact, viewer, http_request)

    def _require_enabled(self, artifact: dict, name: str) -> None:
        query = self.live.manifest(artifact).get(name)
        if query is None or not query.parameters:
            require_governance()

    def plan(
        self,
        artifact: dict,
        name: str,
        raw_filters: Any,
        raw_range: Any,
        viewer: dict | None,
        raw_params: Any = None,
    ) -> Plan:
        from app.instance_config import artifacts_config

        live = self.live
        manifest = live.manifest(artifact)
        query = manifest.get(name)
        if query is None:
            raise ArtifactError("no_such_query", 404, f"this artifact has no query named {name!r}")
        if getattr(query, "over_fetches", False):
            raise ArtifactError(
                "not_filterable",
                422,
                f"query {name!r} reads MCP tool fetches, which readers cannot filter or run with their own values",
            )
        if query.parameters:
            return self._plan_params(artifact, manifest.hash, query, raw_filters, raw_range, raw_params, viewer)
        if raw_params is not None:
            raise ArtifactError(
                "params_not_allowed",
                422,
                f"query {name!r} declares no parameters",
                hint="params apply to a sql entry that declares parameters in queries.json",
            )
        if query.metric is None or not (query.reader_filters or query.reader_time_range):
            raise ArtifactError(
                "not_filterable",
                422,
                f"query {name!r} does not let readers filter it",
                hint="the author opts an entry in with reader_filters / reader_time_range in queries.json",
            )
        filters = reader_filters.decode_filters(raw_filters)
        reader_range = reader_filters.decode_time_range(raw_range)
        if not filters and reader_range is None:
            raise ArtifactError("no_filters", 422, "send at least one filter or a time_range")
        approval, allowed, allow_range = self._policy(query)
        effective = reader_filters.apply(query, filters, reader_range, allowed_keys=allowed, allow_range=allow_range)
        principal, budget_user_id = self._principal(artifact, viewer)
        mode = artifact.get("data_mode") or "none"
        key = reader_filters.run_key(
            {
                "ns": str(artifacts_config().get("host") or ""),
                "artifact": artifact["id"],
                "query": name,
                "manifest": manifest.hash,
                "approval": approval["id"],
                "compiler": COMPILER_VERSION,
                "mode": mode,
                "generation": int(artifact.get("data_generation") or 0),
                "principal": principal,
                "request": effective.material,
                "caps": [
                    live.limits.get("max_rows_per_query"),
                    live.limits.get("max_result_bytes"),
                ],
            }
        )
        return Plan(
            query=effective.query,
            empty_keys=effective.empty_keys,
            run_key=key,
            principal=principal,
            budget_user_id=budget_user_id,
            manifest_hash=manifest.hash,
            approval_id=str(approval["id"]),
            filter_keys=tuple(sorted(filters)),
            used_range=reader_range is not None,
            ttl_s=live._interval(artifact),
        )

    def _plan_params(
        self,
        artifact: dict,
        manifest_hash: str,
        query: Query,
        raw_filters: Any,
        raw_range: Any,
        raw_params: Any,
        viewer: dict | None,
    ) -> Plan:
        from app.instance_config import artifacts_config

        if raw_filters or raw_range:
            raise ArtifactError(
                "filters_not_allowed",
                422,
                f"query {query.name!r} takes reader parameters, not filters or a time_range",
                hint='send params, for example {"params": {"from": "2026-01-01", "to": "2026-03-31"}}',
            )
        values = reader_params.decode(raw_params)
        day = reader_params.today()
        if not values:
            raise ArtifactError(
                "no_filters",
                422,
                "send at least one parameter value in params",
                hint="the defaults are the published result: read it with GET .../data/{name} instead",
            )
        bound = reader_params.bind_entry(query, values, day)
        principal, budget_user_id = self._principal(artifact, viewer)
        live = self.live
        key = reader_filters.run_key(
            {
                "ns": str(artifacts_config().get("host") or ""),
                "artifact": artifact["id"],
                "query": query.name,
                "manifest": manifest_hash,
                "kind": "params",
                "mode": artifact.get("data_mode") or "none",
                "generation": int(artifact.get("data_generation") or 0),
                "principal": principal,
                "request": {"params": bound.values},
                "caps": [
                    live.limits.get("max_rows_per_query"),
                    live.limits.get("max_result_bytes"),
                ],
            }
        )
        return Plan(
            query=query,
            empty_keys=(),
            run_key=key,
            principal=principal,
            budget_user_id=budget_user_id,
            manifest_hash=manifest_hash,
            approval_id="",
            filter_keys=(),
            used_range=False,
            ttl_s=live._interval(artifact),
            kind="params",
            sql=bound.sql,
            param_echo=bound.values,
            param_names=tuple(sorted(values)),
            run_date=day.isoformat(),
        )

    def _load(self, run_key: str) -> dict | None:
        raw = self.cache.kv_get(_entry_key(run_key))
        if not raw:
            return None
        try:
            entry = json.loads(raw)
        except ValueError:
            return None
        return entry if isinstance(entry, dict) else None

    def _save(self, run_key: str, entry: dict, ttl_s: int) -> None:
        self.cache.kv_set(_entry_key(run_key), json.dumps(entry, allow_nan=False), ttl_s=max(1, int(ttl_s)))

    def _running(self, artifact: dict, plan: Plan) -> dict:
        return {
            "status": "running",
            "artifact_id": artifact["id"],
            "query": plan.query.name,
            "principal": plan.principal,
            "started_at": _now().isoformat(),
        }

    def _serve_denial(
        self, artifact: dict, entry: dict, viewer: dict | None, *, check_approval: bool = True
    ) -> str | None:
        live = self.live
        manifest = live.manifest(artifact)
        query = manifest.get(str(entry.get("query")))
        if int(entry.get("data_generation") or 0) != int(artifact.get("data_generation") or 0):
            return "the data settings of this report changed after these numbers were computed"
        if query is None or manifest.hash != entry.get("manifest_hash"):
            return "a newer version of this report replaced the query these numbers came from"
        if entry.get("kind") != "params":
            if check_approval:
                approval, metric = verified_metrics.load_pinned(query)
                if verified_metrics.lapse_reason(query, approval, metric) is not None:
                    return "the approval of this metric no longer holds"
            try:
                _approval, allowed, allow_range = self._policy(query)
            except ArtifactError as exc:
                return exc.message
            if not set(entry.get("filter_keys") or []) <= allowed or (entry.get("used_range") and not allow_range):
                return "the owner of this metric no longer lets readers filter it this way"
        shared = (artifact.get("data_mode") or "none") == "shared"
        user = live._identity(artifact) if shared else viewer
        if user is None:
            return "your access to this query's tables could not be verified"
        if shared:
            from app.auth.elevation import run_unnarrowed

            denial = run_unnarrowed(lambda: live._denial(query, user, entry))
        else:
            denial = live._denial(query, user, entry)
        if denial is not None:
            return denial
        gate = live._stored_gate()
        if gate.active and live._stored_withheld(gate, entry.get("source_bases"), entry.get("tables")):
            return "these numbers read data that can no longer be served from a stored result"
        return None

    def _body(
        self,
        artifact: dict,
        run_key: str,
        entry: dict,
        viewer: dict | None,
        reader: dict | None,
        *,
        disclosed_to: Any = None,
    ) -> dict:
        status = entry.get("status")
        base = {"run_key": run_key, "status": status, "name": entry.get("query")}
        if status == "running":
            return base
        if status != "ready":
            code = entry.get("error_code")
            return {
                **base,
                "status": "failed",
                "error": entry.get("error") or "the run failed",
                **({"error_code": code} if code else {}),
                **query_timing.of(entry),
            }
        try:
            denial = self._serve_denial(artifact, entry, viewer)
        except Exception:
            log.warning("artifacts: could not re-check a filtered result", exc_info=True)
            denial = "your access to this query's tables could not be verified"
        if denial is not None:
            if (artifact.get("data_mode") or "none") == "shared":
                self.cache.kv_delete(_entry_key(run_key))
            return {**base, "status": "failed", "error": denial}
        from src.artifacts.data_approvals import result_open

        if not result_open(artifact, disclosed_to, entry.get("tables")):
            return {**base, "status": "failed", "error": "these numbers read tables you were not allowed to see"}
        refusal = row_cap.stored_refusal(str(entry.get("query")), entry)
        if refusal is not None:
            return {**base, "status": "failed", "error": refusal.message, "error_code": row_cap.CODE}
        manifest = self.live.manifest(artifact)
        query = manifest.get(str(entry["query"]))
        mode = artifact.get("data_mode") or "none"
        now = _now()
        verification = verified_metrics.evaluate(
            query,
            mode=mode,
            row={
                "evidence": entry.get("evidence"),
                "result_id": entry.get("result_id"),
                "truncated": entry.get("truncated"),
            },
            has_object=True,
            now=now,
        )
        withheld = verified_metrics.withholds_rows(verification)
        body = {
            **base,
            "mode": mode,
            "columns": entry.get("columns") or [],
            "rows": [] if withheld else entry.get("rows") or [],
            "row_count": None if withheld else entry.get("row_count") or 0,
            "truncated": False if withheld else bool(entry.get("truncated")),
            "computed_at": entry.get("computed_at"),
            "expires_at": entry.get("expires_at"),
            "result_id": entry.get("result_id"),
            **query_timing.of(entry),
            "filters": entry.get("echo"),
            "error": verification["reason"] if withheld else None,
            "verification": verification,
        }
        if mode == "shared":
            body["verification_detail"] = self._detail(entry, reader)
        return body

    def _detail(self, entry: dict, reader: dict | None) -> dict | None:
        return self.live.evidence_detail(entry.get("evidence"), reader if isinstance(reader, dict) else None)

    def admit(
        self,
        artifact: dict,
        name: str,
        raw_filters: Any,
        raw_range: Any,
        *,
        viewer: dict | None,
        requested_by: str | None,
        http_request: Any = None,
        raw_params: Any = None,
        reader: Any,
    ) -> tuple[int, dict, Plan]:
        self._require_enabled(artifact, name)
        live = self.live
        self._gate(artifact, viewer, http_request, reader=reader)
        plan = self.plan(artifact, name, raw_filters, raw_range, viewer, raw_params)
        hit = self._cached(artifact, plan, viewer, reader)
        if hit is not None:
            return 200, hit, plan
        shared = (artifact.get("data_mode") or "none") == "shared"
        self._refuse_full_cache(artifact["id"])
        holder = uuid4().hex
        lease = _lease_name(plan.run_key)
        ttl_s = self._queued_ttl_s() if shared else self._lease_ttl_s()
        running = {"run_key": plan.run_key, "status": "running", "name": name, "max_wait_s": ttl_s}
        from app.coordination.base import CoordinationUnavailable

        try:
            acquired = self.cache.lease_acquire(lease, holder, ttl_s=ttl_s)
        except CoordinationUnavailable as exc:
            raise ArtifactError(
                "filtered_runs_unavailable", 503, "filtered runs need the coordination backend"
            ) from exc
        if not acquired:
            return 202, running, plan
        handed_off = False
        try:
            hit = self._cached(artifact, plan, viewer, reader)
            if hit is not None:
                return 200, hit, plan
            self._reserve(artifact["id"], plan.budget_user_id)
            self._save(plan.run_key, self._running(artifact, plan), ttl_s)
            if shared:
                try:
                    job = live.jobs.enqueue(
                        JOB_KIND,
                        {
                            "artifact_id": artifact["id"],
                            "query": name,
                            "run_key": plan.run_key,
                            "holder": holder,
                            "requested_by": requested_by,
                            "principal": plan.principal,
                            "filters": raw_filters,
                            "time_range": raw_range,
                            "params": raw_params,
                        },
                        priority=PERSON_WAITING,
                        idempotency_key=f"{JOB_KIND}:{plan.run_key}",
                    )
                except Exception:
                    self._refund(artifact["id"], plan.budget_user_id)
                    self.cache.kv_delete(_entry_key(plan.run_key))
                    raise
                if isinstance(job, dict) and job.get("deduped"):
                    self._refund(artifact["id"], plan.budget_user_id)
                    return 202, running, plan
                handed_off = True
                return 202, running, plan
            entry = self._run_to_entry(artifact, plan, viewer, shared=False, http_request=http_request)
            return 200, self._body(artifact, plan.run_key, entry, viewer, viewer), plan
        finally:
            if not handed_off:
                self.cache.lease_release(lease, holder)

    def _cached(self, artifact: dict, plan: Plan, viewer: dict | None, reader: Any) -> dict | None:
        entry = self._load(plan.run_key)
        if entry is None or entry.get("status") != "ready":
            return None
        from src.artifacts.data_approvals import result_open

        body = self._body(artifact, plan.run_key, entry, viewer, viewer, disclosed_to=reader)
        if body["status"] == "ready" or not result_open(artifact, reader, entry.get("tables")):
            return body
        return None

    def result(
        self,
        artifact: dict,
        name: str,
        run_key: str,
        *,
        viewer: dict | None,
        http_request: Any = None,
        reader: Any,
    ) -> dict:
        self._require_enabled(artifact, name)
        self._gate(artifact, viewer, http_request, reader=reader)
        entry = self._load(run_key)
        principal, _budget = self._principal(artifact, viewer)
        if (
            entry is None
            or entry.get("artifact_id") != artifact["id"]
            or entry.get("query") != name
            or entry.get("principal") != principal
        ):
            raise ArtifactError(
                "run_not_found",
                404,
                "no such run, or its result has expired",
                hint="run the filters again to compute a fresh result",
            )
        return self._body(artifact, run_key, entry, viewer, viewer, disclosed_to=reader)

    def charge_artifact_hour(self, artifact_id: str) -> str:
        per_artifact = self._limit("max_filtered_runs_per_hour", 60)
        hour = _now().strftime("%Y-%m-%dT%H")
        repo = self.live.repo
        with repo.engine.begin() as conn:
            used = repo.bump_counter(conn, "filtered_runs", artifact_id, hour, amount=1)
            if per_artifact and used > per_artifact:
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"this artifact reached its hourly limit of {per_artifact} filtered runs",
                    hint="try again next hour, or raise artifacts.limits.max_filtered_runs_per_hour",
                )
        return hour

    def give_back_artifact_hour(self, artifact_id: str, hour: str) -> None:
        repo = self.live.repo
        with repo.engine.begin() as conn:
            repo.bump_counter(conn, "filtered_runs", artifact_id, hour, amount=-1)

    def _reserve(self, artifact_id: str, budget_user_id: str) -> None:
        self._bump(artifact_id, budget_user_id, 1, enforce=True)

    def _refund(self, artifact_id: str, budget_user_id: str) -> None:
        self._bump(artifact_id, budget_user_id, -1, enforce=False)

    def _bump(self, artifact_id: str, budget_user_id: str, amount: int, *, enforce: bool) -> None:
        now = _now()
        hour = now.strftime("%Y-%m-%dT%H")
        day = now.strftime("%Y-%m-%d")
        per_artifact = self._limit("max_filtered_runs_per_hour", 60)
        per_identity = self._limit("max_filtered_runs_per_identity_per_hour", 300)
        per_day = self._limit("max_refreshes_per_day", 500)
        repo = self.live.repo
        with repo.engine.begin() as conn:
            used = repo.bump_counter(conn, "filtered_runs", artifact_id, hour, amount=amount)
            if enforce and per_artifact and used > per_artifact:
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"this artifact reached its hourly limit of {per_artifact} filtered runs",
                    hint="try again next hour, or raise artifacts.limits.max_filtered_runs_per_hour",
                )
            used = repo.bump_counter(conn, "filtered_runs_identity", budget_user_id, hour, amount=amount)
            if enforce and per_identity and used > per_identity:
                raise ArtifactError(
                    "filtered_runs_quota_exhausted",
                    429,
                    f"this account reached its hourly limit of {per_identity} filtered runs",
                    hint="try again next hour, or raise artifacts.limits.max_filtered_runs_per_identity_per_hour",
                )
            used = repo.bump_counter(conn, "refreshes", artifact_id, day, amount=amount)
            if enforce and per_day and used > per_day:
                raise ArtifactError(
                    "refresh_quota_exhausted",
                    429,
                    f"this artifact reached its daily refresh limit ({per_day})",
                    hint="try again tomorrow, or raise artifacts.limits.max_refreshes_per_day",
                )

    def _ledger_key(self, artifact_id: str) -> str:
        return f"artfr-ledger:{artifact_id}"

    def _ledger(self, artifact_id: str, *, evict: bool = False) -> dict[str, list]:
        raw = self.cache.kv_get(self._ledger_key(artifact_id))
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            return {}
        now = _now().timestamp()
        live: dict[str, list] = {}
        for key, value in data.items():
            if isinstance(value, list) and len(value) in (2, 3) and value[1] > now:
                live[key] = value
            elif evict and isinstance(value, list) and len(value) == 3 and value[2]:
                stored = self._load(key)
                if stored is not None and stored.get("result_id") == value[2]:
                    self.cache.kv_delete(_entry_key(key))
                self.cache.kv_delete(f"{result_records.FILTERED_INDEX_PREFIX}:{value[2]}")
        return live

    def _full_error(self) -> ArtifactError:
        return ArtifactError(
            "filtered_cache_full",
            429,
            "this report's filtered results fill its cache right now",
            hint="try again in a few minutes, or raise artifacts.limits.max_filtered_cache_bytes_per_artifact",
        )

    def _reserve_bytes(
        self, artifact_id: str, run_key: str, size: int, ttl_s: int, result_id: str | None = None
    ) -> None:
        cap = self._limit("max_filtered_cache_bytes_per_artifact", 33554432)
        if not cap:
            return
        lock = f"artfr-ledger-lock:{artifact_id}"
        holder = uuid4().hex
        for _ in range(50):
            if self.cache.lease_acquire(lock, holder, ttl_s=10):
                break
            time.sleep(0.1)
        else:
            raise self._full_error()
        try:
            ledger = self._ledger(artifact_id, evict=True)
            ledger.pop(run_key, None)
            if sum(int(v[0]) for v in ledger.values()) + size > cap:
                raise self._full_error()
            expires = _now().timestamp() + ttl_s
            ledger[run_key] = [size, expires, result_id]
            latest = max(float(v[1]) for v in ledger.values())
            self.cache.kv_set(
                self._ledger_key(artifact_id),
                json.dumps(ledger),
                ttl_s=max(1, int(latest - _now().timestamp()) + 1),
            )
        finally:
            self.cache.lease_release(lock, holder)

    def _refuse_full_cache(self, artifact_id: str) -> None:
        cap = self._limit("max_filtered_cache_bytes_per_artifact", 33554432)
        if cap and sum(int(v[0]) for v in self._ledger(artifact_id).values()) >= cap:
            raise ArtifactError(
                "filtered_cache_full",
                429,
                "this report's filtered results fill its cache right now",
                hint="try again in a few minutes, or raise artifacts.limits.max_filtered_cache_bytes_per_artifact",
            )

    def _run_to_entry(
        self, artifact: dict, plan: Plan, viewer: dict | None, *, shared: bool, http_request: Any = None
    ) -> dict:
        started = query_timing.start()
        try:
            user = self.live._identity(artifact) if shared else viewer
            assert user is not None
            entry = self._execute(artifact, plan, user, shared=shared, http_request=http_request)
            took = query_timing.elapsed_ms(started)
            entry.update(
                result_duration_ms=took, last_attempt_duration_ms=took, last_attempt_status=query_timing.SUCCEEDED
            )
            raw = json.dumps(entry, allow_nan=False)
            self.live._assert_result_size(raw.encode("utf-8"))
            self._reserve_bytes(artifact["id"], plan.run_key, len(raw), plan.ttl_s, entry["result_id"])
            self._save(plan.run_key, entry, plan.ttl_s)
            self.index.put(entry["result_id"], plan.run_key, plan.ttl_s)
            return entry
        except Exception as exc:  # noqa: BLE001
            message = self.live._error_text(exc)
            log.warning("artifacts: filtered run of %s failed: %s", artifact["id"], error_text.raw_text(exc))
            entry = {
                "status": "failed",
                "artifact_id": artifact["id"],
                "query": plan.query.name,
                "principal": plan.principal,
                "error": message,
                "authorization": _is_authorization_failure(exc),
                **({"error_code": code} if (code := _error_code(exc)) else {}),
                "result_duration_ms": None,
                "last_attempt_duration_ms": query_timing.elapsed_ms(started),
                "last_attempt_status": query_timing.FAILED,
            }
            self._save(plan.run_key, entry, min(plan.ttl_s, _FAILURE_TTL_S))
            return entry

    def _execute(self, artifact: dict, plan: Plan, user: dict, *, shared: bool, http_request: Any = None) -> dict:
        if plan.kind == "params":
            return self._execute_params(artifact, plan, user, shared=shared, http_request=http_request)
        live = self.live
        clock = _now()
        query = plan.query
        try:
            resolution = verified_metrics.resolve_for_run(query, clock, plan.empty_keys)
        except CompileError as exc:
            raise ArtifactError("invalid_filters", 422, exc.message) from exc
        if resolution.lapse is not None:
            raise ArtifactError("metric_lapsed", 409, _LAPSE_TEXT[resolution.lapse])
        assert resolution.compiled is not None
        sql = resolution.compiled.sql
        live._assert_executable_sql(sql)
        dependencies = live._dependencies(sql, user)
        tables = dependencies["tables"]
        live.assert_remote_at_run(artifact, query, sql, tables)
        registry_rows = live.catalog.list_all()
        before = provenance.read_versions(tables, registry_rows)
        with bq_references.collect_source_bases() as bases:
            result = live._run(query, user, shared_identity=shared, http_request=http_request, sql=sql)
        scope = result_records.execution_scope(getattr(result, "row_scope", None))
        invalid_time = result_records.invalid_time_count(
            resolution,
            lambda check_sql: live._run(query, user, shared_identity=shared, http_request=http_request, sql=check_sql),
        )
        after = provenance.read_versions(tables, registry_rows)
        evidence = result_records.run_evidence(
            resolution, provenance.pinned_through_run(before, after), clock, None, scope, invalid_time
        )
        core = result_records.result_core(result, clock=clock, ttl_s=plan.ttl_s, evidence=evidence, scope=scope)
        if not shared:
            core["credential"] = result_records.credential_scope(user)
        echo = resolution.compiled.params_echo
        return {
            "status": "ready",
            "artifact_id": artifact["id"],
            "query": query.name,
            "principal": plan.principal,
            "manifest_hash": plan.manifest_hash,
            "data_generation": int(artifact.get("data_generation") or 0),
            "approval_id": plan.approval_id,
            "filter_keys": list(plan.filter_keys),
            "used_range": plan.used_range,
            **core,
            "echo": {"filters": echo.get("filters"), "time_range": echo.get("time_range")},
            "tables": tables,
            "policies": dependencies["policies"],
            "source_bases": live._result_record(bases, sql, tables=tables),
        }

    def _execute_params(
        self, artifact: dict, plan: Plan, user: dict, *, shared: bool, http_request: Any = None
    ) -> dict:
        live = self.live
        clock = _now()
        query = plan.query
        sql = plan.sql
        assert sql is not None
        live._assert_executable_sql(sql)
        dependencies = live._dependencies(sql, user)
        tables = dependencies["tables"]
        live.assert_remote_at_run(artifact, query, sql, tables)
        with bq_references.collect_source_bases() as bases:
            result = live._run(query, user, shared_identity=shared, http_request=http_request, sql=sql)
        scope = result_records.execution_scope(getattr(result, "row_scope", None))
        core = result_records.result_core(result, clock=clock, ttl_s=plan.ttl_s, evidence=None, scope=scope)
        if not shared:
            core["credential"] = result_records.credential_scope(user)
        return {
            "status": "ready",
            "kind": "params",
            "artifact_id": artifact["id"],
            "query": query.name,
            "principal": plan.principal,
            "manifest_hash": plan.manifest_hash,
            "data_generation": int(artifact.get("data_generation") or 0),
            "param_names": list(plan.param_names),
            **core,
            "echo": {"params": plan.param_echo},
            "tables": tables,
            "policies": dependencies["policies"],
            "source_bases": live._result_record(bases, sql, tables=tables),
        }

    def run_job(self, payload: dict) -> dict:
        run_key = str(payload["run_key"])
        lease = _lease_name(run_key)
        holder = str(payload["holder"])
        try:
            artifact = self.live.repo.get(payload["artifact_id"])
            if artifact is None or artifact.get("status") == "trashed":
                return {"skipped": "not_found"}
            try:
                self._gate(artifact, None, reader=COMPUTE)
                plan = self.plan(
                    artifact,
                    payload["query"],
                    payload.get("filters"),
                    payload.get("time_range"),
                    None,
                    payload.get("params"),
                )
            except ArtifactError as exc:
                self._save(
                    run_key,
                    {
                        "status": "failed",
                        "artifact_id": artifact["id"],
                        "query": payload["query"],
                        "principal": payload.get("principal"),
                        "error": exc.message,
                    },
                    _FAILURE_TTL_S,
                )
                return {"failed": exc.code}
            if plan.run_key != run_key:
                self._save(
                    run_key,
                    {
                        "status": "failed",
                        "artifact_id": artifact["id"],
                        "query": payload["query"],
                        "principal": plan.principal,
                        "error": "the report or the metric changed while this run waited",
                    },
                    _FAILURE_TTL_S,
                )
                return {"failed": "superseded"}
            self._start(artifact, plan, lease, holder)
            entry = self._run_to_entry(artifact, plan, None, shared=True)
            return {"status": entry["status"]}
        finally:
            self.cache.lease_release(lease, holder)

    def _start(self, artifact: dict, plan: Plan, lease: str, holder: str) -> None:
        ttl_s = self._lease_ttl_s()
        if not self.cache.lease_renew(lease, holder, ttl_s=ttl_s):
            self.cache.lease_acquire(lease, holder, ttl_s=ttl_s)
        current = self._load(plan.run_key)
        if current is None or current.get("status") == "running":
            self._save(plan.run_key, self._running(artifact, plan), ttl_s)

    def viewer_numbers_item(self, artifact: dict, result_id: str, reader: dict | None) -> dict | None:
        from app.api.artifacts_reader import NUMBERS_COLUMN_LIMIT, NUMBERS_ROW_LIMIT

        run_key = self.index.get(result_id)
        entry = self._load(run_key) if run_key else None
        if (
            entry is None
            or entry.get("status") != "ready"
            or entry.get("artifact_id") != artifact["id"]
            or entry.get("result_id") != result_id
            or (artifact.get("data_mode") or "none") != "viewer"
            or not isinstance(reader, dict)
            or entry.get("credential") != result_records.credential_scope(reader)
        ):
            return None
        try:
            principal, _budget = self._principal(artifact, reader)
        except ArtifactError:
            return None
        if entry.get("principal") != principal:
            return None
        now = _now()
        query = self.live.manifest(artifact).get(str(entry.get("query")))
        item: dict[str, Any] = {
            "name": str(entry.get("query")),
            "columns": [],
            "rows": [],
            "total_rows": 0,
            "mode": "viewer",
            "exact": True,
            "refreshed_at": entry.get("computed_at"),
            "verification": verified_metrics.unavailable(query, now),
        }
        expires = entry.get("expires_at")
        if expires and datetime.fromisoformat(expires) <= now:
            item["error"] = "this result expired and is not recomputed"
            return item
        verification = verified_metrics.evaluate(
            query,
            mode="viewer",
            row={
                "evidence": entry.get("evidence"),
                "result_id": result_id,
                "truncated": entry.get("truncated"),
            },
            has_object=True,
            now=now,
        )
        item["verification"] = verification
        item["filters"] = entry.get("echo")
        if verified_metrics.withholds_rows(verification):
            item["error"] = verification["reason"]
            return item
        try:
            denial = self._serve_denial(artifact, entry, reader, check_approval=False)
        except Exception:
            log.warning("artifacts: could not re-check a filtered result", exc_info=True)
            denial = "your access to this query's tables could not be verified"
        if denial is not None:
            item["error"] = denial
            item["verification"] = verified_metrics.unavailable(query, now)
            return item
        refusal = row_cap.stored_refusal(str(entry.get("query")), entry)
        if refusal is not None:
            item["error"] = refusal.message
            return item
        columns = [c.get("name") if isinstance(c, dict) else c for c in entry.get("columns") or []]
        rows = entry.get("rows") or []
        item["columns"] = columns[:NUMBERS_COLUMN_LIMIT]
        item["rows"] = [list(row)[:NUMBERS_COLUMN_LIMIT] for row in rows[:NUMBERS_ROW_LIMIT]]
        item["total_rows"] = len(rows)
        item["detail"] = self.live.evidence_detail(entry.get("evidence"), reader)
        return item

    def action_result(self, artifact: dict, result_id: str, reader: dict | None, *, disclosed_to: Any) -> dict | None:
        run_key = self.index.get(result_id)
        entry = self._load(run_key) if run_key else None
        if (
            entry is None
            or entry.get("status") != "ready"
            or entry.get("artifact_id") != artifact["id"]
            or entry.get("result_id") != result_id
        ):
            return None
        mode = artifact.get("data_mode") or "none"
        if mode not in ("viewer", "shared"):
            return None
        if mode == "viewer" and (
            not isinstance(reader, dict) or entry.get("credential") != result_records.credential_scope(reader)
        ):
            return None
        try:
            if entry.get("kind") != "params":
                require_governance()
            self._gate(artifact, reader, reader=disclosed_to)
            principal, _budget = self._principal(artifact, reader)
        except ArtifactError:
            return None
        if entry.get("principal") != principal:
            return None
        expires = entry.get("expires_at")
        if expires and datetime.fromisoformat(expires) <= _now():
            return {
                "state": "expired",
                "query": entry.get("query"),
                "reason": "this result expired and is not recomputed",
            }
        body = self._body(artifact, str(run_key), entry, reader if mode == "viewer" else None, reader)
        if body["status"] != "ready" or body.get("error"):
            return {"state": "withheld", "query": entry.get("query"), "reason": body.get("error") or "unavailable"}
        return {
            "state": "ready",
            "query": str(entry.get("query")),
            "columns": body.get("columns") or [],
            "rows": body.get("rows") or [],
            "row_count": body.get("row_count") or 0,
            "truncated": bool(body.get("truncated")),
            "computed_at": body.get("computed_at"),
            "expires_at": body.get("expires_at"),
            "result_id": result_id,
            "filters": body.get("filters"),
            "verification": body.get("verification"),
        }

    def stored_dependencies(self, result_id: str) -> tuple[Any, Any]:
        run_key = self.index.get(result_id)
        entry = self._load(run_key) if run_key else None
        if entry is None:
            return None, None
        return entry.get("tables"), entry.get("policies")

    def owned_query_name(self, artifact: dict, result_id: str, reader: dict | None) -> str | None:
        run_key = self.index.get(result_id)
        entry = self._load(run_key) if run_key else None
        if (
            entry is None
            or entry.get("status") != "ready"
            or entry.get("artifact_id") != artifact["id"]
            or entry.get("result_id") != result_id
        ):
            return None
        if (artifact.get("data_mode") or "none") == "viewer":
            if not isinstance(reader, dict) or entry.get("credential") != result_records.credential_scope(reader):
                return None
        try:
            principal, _budget = self._principal(artifact, reader)
        except ArtifactError:
            return None
        if entry.get("principal") != principal:
            return None
        return str(entry.get("query") or "") or None

    def numbers_item(self, artifact: dict, result_id: str, reader: dict | None, *, disclosed_to: Any = None) -> dict:
        now = _now()
        run_key = self.index.get(result_id)
        entry = self._load(run_key) if run_key else None
        if (
            entry is None
            or entry.get("status") != "ready"
            or entry.get("artifact_id") != artifact["id"]
            or entry.get("result_id") != result_id
            or (artifact.get("data_mode") or "none") != "shared"
        ):
            return {
                "name": "filtered result",
                "columns": [],
                "rows": [],
                "total_rows": 0,
                "error": "this filtered result has expired; run the filters again from the document",
                "verification": verified_metrics.unavailable(None, now),
            }
        body = self._body(artifact, str(run_key), entry, None, reader, disclosed_to=disclosed_to)
        if body["status"] != "ready":
            return {
                "name": str(entry.get("query")),
                "columns": [],
                "rows": [],
                "total_rows": 0,
                "error": body.get("error"),
                "verification": verified_metrics.unavailable(
                    self.live.manifest(artifact).get(str(entry["query"])), now
                ),
            }
        from app.api.artifacts_reader import NUMBERS_COLUMN_LIMIT, NUMBERS_ROW_LIMIT

        columns = [c.get("name") if isinstance(c, dict) else c for c in body["columns"]]
        return {
            "name": str(entry["query"]),
            "columns": columns[:NUMBERS_COLUMN_LIMIT],
            "rows": [list(row)[:NUMBERS_COLUMN_LIMIT] for row in body["rows"][:NUMBERS_ROW_LIMIT]],
            "total_rows": len(body["rows"]),
            "error": body.get("error"),
            "verification": body["verification"],
            "detail": body.get("verification_detail"),
            "filters": body.get("filters"),
        }


def filtered_runs(consumer: str) -> FilteredRuns:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    return FilteredRuns(attribute(live_data_service(), consumer))


__all__ = ["JOB_KIND", "FilteredRuns", "filtered_runs"]
