from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from src.artifacts import action_inputs, actions
from src.artifacts.errors import ArtifactError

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
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(_reader_id(reader), action["agent_id"])
    if agent is None:
        return {"agent": None, "runnable": False, "template_current": False, "tools": []}
    current = actions.template_fingerprint(agent["id"]) == action.get("fingerprint")
    return {
        "agent": {"id": agent["id"], "name": agent.get("name")},
        "runnable": True,
        "template_current": current,
        "tools": actions.policy_tools(agent["id"]) if current else [],
    }


def payload_allowed(artifact: dict, reader: dict, http_request: Any = None) -> bool:
    from src.artifacts.live_data import live_data_service
    from src.source_access.refusals import SourceAccessRefusal

    live = live_data_service()
    mode = artifact.get("data_mode") or "none"
    try:
        if mode == "viewer":
            return live.viewer_inspection_gate(artifact, reader, http_request) is None
        if mode == "shared":
            live._require_audience(artifact)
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


def _check_template(action: dict[str, Any], reader: dict, *, frozen_fingerprint: str | None = None) -> dict[str, Any]:
    from src.repositories import agents_repo

    agent = agents_repo().get_runnable_by_slug(_reader_id(reader), action["agent_id"])
    if agent is None:
        raise _refuse(
            "agent_not_runnable",
            403,
            "you may not run the agent this action uses",
            hint="ask the report's author or an admin to share the agent with you",
        )
    current = actions.template_fingerprint(agent["id"])
    expected = frozen_fingerprint or action.get("fingerprint")
    if current is None or current != expected or current != action.get("fingerprint"):
        raise _refuse(
            "action_template_changed",
            409,
            "the agent behind this action changed after the report was published",
            hint="the author republishes the report with its actions to approve the new agent",
        )
    return agent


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
    agent = _check_template(action, reader)
    result_ids = dict(result_ids or {})
    unknown = sorted(set(result_ids) - set(action["inputs"]))
    if unknown:
        raise _refuse("unknown_action_input", 422, f"this action has no input {', '.join(unknown)}")
    resolved = [
        action_inputs.resolve_input(artifact, alias, query, result_ids.get(alias), reader, http_request)
        for alias, query in action["inputs"].items()
    ]
    task = actions.render_task(action["task"], {i.alias: i.serialized for i in resolved})
    payload = {
        "task": task,
        "inputs": [i.summary() | {"rows": i.rows, "result_id": i.result_id} for i in resolved],
        "agent": {"id": agent["id"], "name": agent.get("name")},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    if len(encoded.encode("utf-8")) > action_inputs.MAX_PAYLOAD_BYTES:
        raise _refuse("action_payload_too_large", 413, "the task with its numbers is too large to hand to an agent")
    payload_hash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    if resolved and (artifact.get("data_mode") == "shared"):
        scope_mode, scope_key = "shared", action_inputs.shared_context_key(resolved)
    else:
        scope_mode, scope_key = "viewer", _reader_id(reader)
    repo = _repo()
    existing = repo.find_reserved(artifact["id"], int(version["number"]), action_id, scope_key)
    if existing is not None:
        existing = _settle(repo, existing)
        return {
            "state": "already_started",
            "run": view(existing, owner=existing["reader_user_id"] == _reader_id(reader)),
        }
    run = repo.upsert_prepared(
        artifact_id=artifact["id"],
        version_number=int(version["number"]),
        action_id=action_id,
        actions_hash=str(version.get("actions_hash") or ""),
        agent_id=agent["id"],
        template_fingerprint=str(action["fingerprint"]),
        reader_user_id=_reader_id(reader),
        scope_mode=scope_mode,
        scope_key=scope_key,
        frozen_payload=payload,
        payload_hash=payload_hash,
        ttl_seconds=PREPARE_TTL_SECONDS,
    )
    return {"state": "prepared", "run": view(run, owner=True)}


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


def reserve(artifact: dict, reader: dict, run_id: str, payload_hash: str) -> tuple[str, dict[str, Any]]:
    actions.require_enabled()
    repo = _repo()
    run = repo.get(run_id)
    if run is None or run["artifact_id"] != artifact["id"] or run["reader_user_id"] != _reader_id(reader):
        raise _refuse("action_run_not_found", 404, "no such action run")
    run = _settle(repo, run)
    if run["status"] == "expired":
        raise _refuse(
            "action_prepare_expired",
            409,
            "this preview expired or was replaced by a newer one",
            hint="prepare the action again",
        )
    if run["status"] != "prepared":
        return "existing", view(run, owner=True)
    if payload_hash != run["payload_hash"]:
        raise _refuse(
            "action_payload_changed",
            409,
            "the task you confirmed is not the one that was prepared",
            hint="prepare the action again and confirm what you see",
        )
    prepared_until = run["prepared_expires_at"]
    if prepared_until <= datetime.now(UTC):
        repo.finish(run_id, "expired", from_statuses=("prepared",))
        raise _refuse("action_prepare_expired", 409, "this preview expired", hint="prepare the action again")
    version = _head_version(artifact)
    if int(version["number"]) != int(run["version_number"]):
        raise _refuse(
            "action_version_changed",
            409,
            "the report was republished after this preview",
            hint="prepare the action again on the current version",
        )
    from src.artifacts.action_session import action_mode_available

    if not action_mode_available(run["agent_id"]):
        raise _refuse(
            "action_mode_unavailable",
            409,
            "this agent has no action policy, so its actions cannot run",
            hint="an owner sets the tools the agent may call with `agnes agent action-policy`",
        )
    declared = _declared(version, run["action_id"])
    _check_template(declared, reader, frozen_fingerprint=run["template_fingerprint"])
    outcome, row = repo.reserve(run_id, _reader_id(reader), payload_hash)
    if outcome == "reserved" and row is not None:
        return "reserved", view(row, owner=True)
    if outcome == "conflict":
        holder = repo.find_reserved(artifact["id"], int(run["version_number"]), run["action_id"], run["scope_key"])
        if holder is not None:
            return "existing", view(holder, owner=holder["reader_user_id"] == _reader_id(reader))
        raise _refuse("action_conflict", 409, "another confirmation is in progress; check the action's status")
    current = repo.get(run_id)
    if current is not None and current["status"] != "prepared":
        return "existing", view(current, owner=True)
    if current is not None and current["payload_hash"] != payload_hash:
        raise _refuse(
            "action_payload_changed",
            409,
            "the task you confirmed is not the one that was prepared",
            hint="prepare the action again and confirm what you see",
        )
    raise _refuse("action_prepare_expired", 409, "this preview is no longer valid", hint="prepare the action again")


JOB_KIND = "report-action-start"


def confirm(artifact: dict, reader: dict, run_id: str, payload_hash: str) -> dict[str, Any]:
    actions.require_enabled()
    outcome, shown = reserve(artifact, reader, run_id, payload_hash)
    if outcome != "reserved":
        return {"state": "already_started", "run": shown}
    repo = _repo()
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue(JOB_KIND, {"run_id": run_id}, max_attempts=1, idempotency_key=f"{JOB_KIND}:{run_id}")
    except Exception as exc:
        _finish(repo, run_id, "failed", from_statuses=("running",), error_code="start_not_queued")
        raise _refuse(
            "action_start_failed", 503, "the action could not be queued", hint="try again in a moment"
        ) from exc
    return {"state": "started", "run": shown}


async def start_run(manager: Any, run_id: str) -> str:
    from app.chat.action_mode import ActionModeRefused
    from app.chat.manager import UserMessagePersistedButUndelivered
    from src.artifacts.action_session import start_action_session
    from src.repositories import users_repo

    repo = _repo()
    run = await asyncio.to_thread(repo.get, run_id)
    if run is None or run["status"] != "running" or run.get("session_id"):
        return "skipped"
    reader = await asyncio.to_thread(users_repo().get_by_id, run["reader_user_id"])
    current = await asyncio.to_thread(actions.template_fingerprint, run["agent_id"])
    if current is None or current != run["template_fingerprint"]:
        await asyncio.to_thread(
            _finish, repo, run_id, "failed", from_statuses=("running",), error_code="action_template_changed"
        )
        return "failed"
    payload = run["frozen_payload"]

    async def bind(session_id: str) -> None:
        await asyncio.to_thread(repo.bind_session, run_id, session_id)

    try:
        await start_action_session(
            manager,
            agent_id=run["agent_id"],
            reader=dict(reader),
            task_text=payload["task"],
            frozen_inputs=payload["inputs"],
            run_id=run_id,
            title=f"Action: {run['action_id']}",
            on_created=bind,
        )
    except ActionModeRefused as exc:
        await asyncio.to_thread(_finish, repo, run_id, "failed", from_statuses=("running",), error_code=exc.code)
        return "failed"
    except UserMessagePersistedButUndelivered:
        await asyncio.to_thread(
            _finish, repo, run_id, "unknown", from_statuses=("running",), error_code="task_delivery_unconfirmed"
        )
        return "unknown"
    except Exception:
        await asyncio.to_thread(
            _finish, repo, run_id, "failed", from_statuses=("running",), error_code="session_start_failed"
        )
        return "failed"
    return "started"


def settle_failed_start(run_id: str) -> str | None:
    repo = _repo()
    run = repo.get(run_id)
    if run is None or run["status"] != "running":
        return None
    if run.get("session_id"):
        _finish(repo, run_id, "unknown", from_statuses=("running",), error_code="start_interrupted")
        return "unknown"
    _finish(repo, run_id, "failed", from_statuses=("running",), error_code="start_failed")
    return "failed"


def _frozen_label(run: dict[str, Any]) -> str | None:
    from src.repositories import artifacts_repo

    version = artifacts_repo().get_version(run["artifact_id"], int(run["version_number"])) or {}
    for action in version.get("actions") or []:
        if action.get("id") == run["action_id"]:
            return str(action.get("label") or "") or None
    return None


def status(artifact: dict, reader: dict, run_id: str, http_request: Any = None) -> dict[str, Any]:
    repo = _repo()
    run = repo.get(run_id)
    if run is None or run["artifact_id"] != artifact["id"]:
        raise _refuse("action_run_not_found", 404, "no such action run")
    owner = run["reader_user_id"] == _reader_id(reader)
    if not owner and not (run["scope_mode"] == "shared" and run["status"] in RESERVED + ("failed", "cancelled")):
        raise _refuse("action_run_not_found", 404, "no such action run")
    reveal = not owner or payload_allowed(artifact, reader, http_request)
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
