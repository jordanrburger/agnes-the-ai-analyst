from __future__ import annotations

import hashlib
import json
import logging
from datetime import UTC, datetime
from typing import Any

from src.artifacts import action_inputs, actions
from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

PREPARE_TTL_SECONDS = 600
UNKNOWN_AFTER_SECONDS = 3600
RESERVED = ("running", "succeeded", "unknown")
OUTCOMES = ("succeeded", "failed", "unknown", "cancelled")


def _refuse(code: str, status: int, message: str, hint: str | None = None) -> ArtifactError:
    return ArtifactError(code, status, message, hint=hint)


def _repo() -> Any:
    from src.repositories import report_action_runs_repo

    return report_action_runs_repo()


def _reader_id(reader: dict) -> str:
    return str(reader["id"])


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def view(run: dict[str, Any], *, owner: bool, reveal: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": run["id"],
        "artifact_id": run["artifact_id"],
        "version": run["version_number"],
        "action_id": run["action_id"],
        "status": run["status"],
        "scope": run["scope_mode"],
        "external_link": run.get("external_link"),
        "error_code": run.get("error_code"),
        "created_at": _iso(run.get("created_at")),
        "confirmed_at": _iso(run.get("confirmed_at")),
        "finished_at": _iso(run.get("finished_at")),
        "mine": owner,
    }
    if owner:
        out.update(
            {
                "session_id": run.get("session_id"),
                "payload_hash": run["payload_hash"],
                "prepared_expires_at": _iso(run.get("prepared_expires_at")),
            }
        )
        if reveal:
            payload = run.get("frozen_payload") or {}
            out.update(
                {
                    "task": payload.get("task"),
                    "inputs": payload.get("inputs") or [],
                    "agent": payload.get("agent"),
                }
            )
        else:
            out["payload_withheld"] = True
    return out


def describe(version: dict[str, Any], action: dict[str, Any], reader: dict) -> dict[str, Any]:
    try:
        agent = runnable_agent(action["agent_id"], reader)
    except ArtifactError as exc:
        return {"agent": None, "runnable": False, "reason": exc.message}
    return {"agent": {"id": agent["id"], "name": agent.get("name")}, "runnable": True}


def payload_allowed(artifact: dict, reader: dict, http_request: Any = None, agent_id: str | None = None) -> bool:
    from src.artifacts.audience import with_agent_owner
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service
    from src.source_access.refusals import SourceAccessRefusal

    live = attribute(live_data_service(), "action_inputs")
    mode = artifact.get("data_mode") or "none"
    try:
        if mode == "viewer":
            return live.viewer_inspection_gate(artifact, reader, http_request) is None
        if mode == "shared":
            live._require_audience(artifact, reader=with_agent_owner(reader, agent_id))
    except (ArtifactError, SourceAccessRefusal):
        return False
    return True


def _head_version(artifact: dict) -> dict[str, Any]:
    from src.repositories import artifacts_repo

    number = artifact.get("head_version")
    version = artifacts_repo().get_version(artifact["id"], int(number)) if number else None
    if version is None or version.get("state") != "live":
        raise _refuse("no_such_version", 404, "this artifact has no published version")
    return version


def _declared(version: dict[str, Any], action_id: str) -> dict[str, Any]:
    for action in version.get("actions") or []:
        if action.get("id") == action_id:
            return action
    raise _refuse("action_not_found", 404, f"this version declares no action {action_id!r}")


def runnable_agent(agent_ref: str, reader: dict) -> dict[str, Any]:
    from app.auth.run_identity import agent_run_block
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(_reader_id(reader), agent_ref)
    if agent is None or agent_run_block(agent, _reader_id(reader)):
        raise _refuse(
            "agent_not_runnable",
            403,
            "you may not run the agent this action uses",
            hint="ask the report's author or an admin to share the agent with you",
        )
    return agent


def _frozen_label(run: dict[str, Any]) -> str | None:
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(run["artifact_id"], int(run["version_number"])) or {}
    for action in version.get("actions") or []:
        if action.get("id") == run["action_id"]:
            return str(action.get("label") or "") or None
    return None


def preview_view(run: dict[str, Any], artifact: dict) -> dict[str, Any]:
    payload = run.get("frozen_payload") or {}
    return {
        "id": run["id"],
        "artifact_id": run["artifact_id"],
        "share_id": artifact.get("share_id"),
        "version": run["version_number"],
        "action_id": run["action_id"],
        "action_label": _frozen_label(run),
        "task": payload.get("task"),
        "inputs": [
            {k: v for k, v in item.items() if k not in ("rows", "result_id")} for item in payload.get("inputs") or []
        ],
        "agent": payload.get("agent"),
        "expires_at": _iso(run.get("prepared_expires_at")),
    }


def prepare(
    artifact: dict,
    reader: dict,
    action_id: str,
    result_ids: dict[str, str] | None,
    http_request: Any = None,
    expected_version: int | None = None,
) -> dict[str, Any]:
    actions.require_enabled()
    version = _head_version(artifact)
    if expected_version is not None and int(version["number"]) != int(expected_version):
        raise _refuse(
            "action_version_changed",
            409,
            "the report was republished after you opened it",
            hint="reload the report and open the action again",
        )
    action = _declared(version, action_id)
    agent = runnable_agent(action["agent_id"], reader)
    result_ids = dict(result_ids or {})
    unknown = sorted(set(result_ids) - set(action["inputs"]))
    if unknown:
        raise _refuse("unknown_action_input", 422, f"this action has no input {', '.join(unknown)}")
    resolved = [
        action_inputs.resolve_input(artifact, alias, query, result_ids.get(alias), reader, http_request, agent["id"])
        for alias, query in action["inputs"].items()
    ]
    task = actions.render_task(action["task"], {i.alias: i.serialized for i in resolved})
    payload = {
        "task": task,
        "inputs": [i.summary() for i in resolved],
        "agent": {"id": agent["id"], "name": agent.get("name")},
    }
    if (artifact.get("data_mode") or "none") == "viewer":
        payload["bindings"] = {i.alias: i.bindings for i in resolved}
    payload["certified"] = {i.alias: i.certified for i in resolved if i.certified is not None}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) > action_inputs.MAX_PAYLOAD_BYTES:
        raise _refuse("action_payload_too_large", 413, "the task with its numbers is too large to hand to an agent")
    run = _repo().upsert_prepared(
        artifact_id=artifact["id"],
        version_number=int(version["number"]),
        action_id=action_id,
        actions_hash=str(version.get("actions_hash") or ""),
        agent_id=agent["id"],
        template_fingerprint=str(action.get("fingerprint") or ""),
        reader_user_id=_reader_id(reader),
        scope_mode="viewer",
        scope_key=_reader_id(reader),
        frozen_payload=payload,
        payload_hash=hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
        ttl_seconds=PREPARE_TTL_SECONDS,
    )
    return preview_view(run, artifact)


def certified_inputs_allowed(artifact: dict, reader: dict, run: dict[str, Any]) -> bool:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service
    from src.artifacts.queries import parse_manifest

    payload = run.get("frozen_payload") or {}
    recorded = payload.get("certified")
    inputs = payload.get("inputs") or []
    if not inputs or recorded == {}:
        return True
    try:
        live = attribute(live_data_service(), "action_inputs")
        seen = {**artifact, "head_version": int(run["version_number"])}
        version = live._head_version(seen)
        if version is not None and not version.get("queries_key"):
            return not recorded
        stored = live._stored_manifest(seen)
        if stored is None:
            return False
        manifest = parse_manifest(stored).bound_to(artifact["id"])
        for item in inputs:
            query = manifest.get(str(item.get("query")))
            proof = (recorded or {}).get(item.get("alias"))
            if query is None and proof is not None:
                return False
            if live.certified_denial(artifact, query, reader, proof) is not None:
                return False
        return True
    except Exception:
        log.warning("report actions: could not re-check the certification behind a task", exc_info=True)
        return False


def _recheck_entitlements(artifact: dict, reader: dict, run: dict[str, Any]) -> None:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    bindings = (run.get("frozen_payload") or {}).get("bindings")
    denial: str | None = None
    if (artifact.get("data_mode") or "none") == "viewer":
        aliases = {i.get("alias") for i in (run.get("frozen_payload") or {}).get("inputs") or []}
        if not isinstance(bindings, dict) or set(bindings) != aliases:
            denial = "your access to this data could not be verified"
        else:
            live = attribute(live_data_service(), "action_inputs")
            denial = next((d for d in (live.entitlement_denial(reader, b) for b in bindings.values()) if d), None)
    if denial or not certified_inputs_allowed(artifact, reader, run):
        raise _refuse(
            "action_input_unavailable",
            409,
            "the numbers behind this task are not available to you right now",
            hint="prepare the action again",
        )


def load_preview(
    artifact: dict, reader: dict, action_id: str, preview_id: str, http_request: Any = None
) -> dict[str, Any]:
    actions.require_enabled()
    run = _repo().get(preview_id)
    if (
        run is None
        or run["artifact_id"] != artifact["id"]
        or run["reader_user_id"] != _reader_id(reader)
        or run["action_id"] != action_id
        or run["status"] not in ("prepared", "expired")
    ):
        raise _refuse("action_preview_not_found", 404, "no such action preview")
    if run["status"] == "expired" or run["prepared_expires_at"] <= datetime.now(UTC):
        raise _refuse(
            "action_preview_expired",
            409,
            "this preview expired or was replaced by a newer one",
            hint="prepare the action again",
        )
    version = _head_version(artifact)
    if int(version["number"]) != int(run["version_number"]):
        raise _refuse(
            "action_version_changed",
            409,
            "the report was republished after this preview",
            hint="prepare the action again on the current version",
        )
    _declared(version, action_id)
    if not payload_allowed(artifact, reader, http_request, run["agent_id"]):
        raise _refuse(
            "action_input_unavailable",
            409,
            "the numbers behind this task are not available to you right now",
            hint="prepare the action again",
        )
    _recheck_entitlements(artifact, reader, run)
    runnable_agent(run["agent_id"], reader)
    return run


def bind_preview_session(preview_id: str, session_id: str) -> None:
    _repo().bind_preview_session(preview_id, session_id)


def _announce(run: dict[str, Any] | None) -> None:
    if run is not None and run.get("status") in OUTCOMES:
        from src.artifacts import action_notify

        action_notify.announce(run)


def _finish(repo: Any, run_id: str, to_status: str, **kwargs: Any) -> dict[str, Any] | None:
    row = repo.finish(run_id, to_status, **kwargs)
    _announce(row)
    return row


def _settle(repo: Any, run: dict[str, Any]) -> dict[str, Any]:
    if run["status"] == "prepared" and run["prepared_expires_at"] <= datetime.now(UTC):
        expired = repo.finish(run["id"], "expired", from_statuses=("prepared",))
        return expired or repo.get(run["id"]) or run
    if run["status"] == "running":
        stale = repo.mark_unknown_if_stale(run["id"], UNKNOWN_AFTER_SECONDS)
        if stale is not None:
            _announce(stale)
            return stale
    return run


def retire_queued_start(run_id: str) -> str | None:
    repo = _repo()
    run = repo.get(run_id)
    if run is None or run["status"] != "running":
        return None
    outcome = "unknown" if run.get("session_id") else "failed"
    _finish(repo, run_id, outcome, from_statuses=("running",), error_code="execution_retired")
    return outcome


def status(artifact: dict, reader: dict, run_id: str, http_request: Any = None) -> dict[str, Any]:
    repo = _repo()
    run = repo.get(run_id)
    if run is None or run["artifact_id"] != artifact["id"]:
        raise _refuse("action_run_not_found", 404, "no such action run")
    owner = run["reader_user_id"] == _reader_id(reader)
    if not owner and not (run["scope_mode"] == "shared" and run["status"] in RESERVED + ("failed", "cancelled")):
        raise _refuse("action_run_not_found", 404, "no such action run")
    reveal = not owner or (
        payload_allowed(artifact, reader, http_request) and certified_inputs_allowed(artifact, reader, run)
    )
    settled = _settle(repo, run)
    out = view(settled, owner=owner, reveal=reveal)
    out["action_label"] = _frozen_label(settled)
    if owner and reveal and settled["status"] == "running":
        from src.artifacts import action_dispatch

        out["approval"] = action_dispatch.open_approval(settled["id"])
    return out


def record_outcome(
    run_id: str, to_status: str, *, external_link: str | None = None, error_code: str | None = None
) -> dict[str, Any] | None:
    if to_status not in OUTCOMES:
        raise ValueError(f"not an outcome: {to_status}")
    return _finish(
        _repo(),
        run_id,
        to_status,
        from_statuses=("running", "unknown"),
        external_link=external_link,
        error_code=error_code,
    )


def run_for_session(session_id: str) -> dict[str, Any] | None:
    return _repo().get_by_session(session_id)
