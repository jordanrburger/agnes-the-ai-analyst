from __future__ import annotations

import asyncio
import hmac
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.chat import admin_changes
from app.chat.admin_changes import HeldRequest, request_digest, unseal_request
from src.audit_context import admin_change_attribution, broker_replay
from src.chat_admin_policy import policy_for

logger = logging.getLogger(__name__)

EXECUTION_TOKEN_TTL = timedelta(seconds=60)
REPLAY_TIMEOUT_S = 120.0


class DecisionRefused(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


_REFUSALS: dict[str, tuple[int, str]] = {
    "admin_change_not_found": (404, "This admin change does not exist."),
    "admin_change_expired": (410, "This admin change expired. Ask the chat to make it again."),
    "admin_change_already_decided": (409, "This admin change was already decided."),
    "admin_change_digest_mismatch": (409, "The request changed since it was shown. Reload and decide again."),
    "admin_change_feature_off": (409, "Admin changes from a chat are switched off."),
    "admin_change_not_eligible": (409, "This conversation can no longer make admin changes."),
    "admin_change_policy_deny": (409, "Your administrator no longer lets a chat make this kind of change."),
}


def _refused(code: str) -> DecisionRefused:
    status, message = _REFUSALS[code]
    return DecisionRefused(status, code, message)


def _repo() -> Any:
    from src import repositories

    return repositories.chat_admin_changes_repo()


def _audit(user_id: str, action: str, row: dict, extra: dict[str, Any], result: str) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=user_id,
        action=action,
        resource=f"admin_change:{row['id']}",
        params={"admin_change_id": row["id"], "chat_session_id": row["chat_session_id"], **extra},
        result=result,
    )


def _expire(row: dict, reason: str, now: datetime) -> dict | None:
    expired = _repo().expire(row["id"], reason=reason, now=now)
    if expired is not None:
        _audit(
            row["user_id"],
            "chat.admin_change.expire",
            row,
            {"reason": reason, "category": row.get("category")},
            "success",
        )
        admin_changes.publish_change(expired)
    return expired


def _recheck(row: dict, now: datetime) -> None:
    from app.auth.admin_gate import chat_admin_writes_on, chat_admin_writes_session_eligible

    if not chat_admin_writes_on():
        _expire(row, "switch_off", now)
        raise _refused("admin_change_feature_off")
    if not chat_admin_writes_session_eligible(row["chat_session_id"], row["user_id"]):
        _expire(row, "context_closed", now)
        raise _refused("admin_change_not_eligible")
    try:
        policy = policy_for(row["category"])
    except Exception:
        logger.warning("admin change %s: policy unreadable on decision", row["id"], exc_info=True)
        policy = "ask"
    if policy == "deny":
        _expire(row, "policy_deny", now)
        raise _refused("admin_change_policy_deny")


def decide(*, change_id: str, user_id: str, decision: str, digest: str, now: datetime) -> dict:
    repo = _repo()
    row = repo.get(change_id)
    if row is None or str(row.get("user_id")) != str(user_id):
        raise _refused("admin_change_not_found")
    state = admin_changes.effective_state(row, now)
    if state == "expired":
        if row.get("state") == "pending":
            _expire(row, "timeout", now)
        raise _refused("admin_change_expired")
    if state != "pending":
        raise _refused("admin_change_already_decided")
    if not hmac.compare_digest(str(row.get("request_digest") or "").encode("utf-8"), str(digest or "").encode("utf-8")):
        raise _refused("admin_change_digest_mismatch")
    if decision == "decline":
        declined = repo.decline(change_id, by_user_id=user_id, now=now, reason="declined_by_person")
        if declined is None:
            raise _refused("admin_change_already_decided")
        _audit(
            user_id,
            "chat.admin_change.decline",
            declined,
            {"category": declined.get("category"), "route": declined.get("route_template")},
            "success",
        )
        admin_changes.publish_change(declined)
        return {"state": "declined"}
    if decision != "run":
        raise _refused("admin_change_already_decided")
    _recheck(row, now)
    jti = uuid.uuid4().hex
    approved = repo.approve(change_id, by_user_id=user_id, execution_jti=jti, now=now)
    if approved is None:
        latest = repo.get(change_id)
        if latest is not None and admin_changes.effective_state(latest, now) == "expired":
            if latest.get("state") == "pending":
                _expire(latest, "timeout", now)
            raise _refused("admin_change_expired")
        raise _refused("admin_change_already_decided")
    _audit(
        user_id,
        "chat.admin_change.approve",
        approved,
        {
            "category": approved.get("category"),
            "route": approved.get("route_template"),
            "digest": approved.get("request_digest"),
        },
        "success",
    )
    admin_changes.publish_change(approved)
    return {"state": "approved", "execution_jti": jti}


def _held_from(row: dict, raw_query: str, body: bytes, idempotency_key: str = "") -> HeldRequest:
    return HeldRequest(
        method=str(row["method"]),
        path=str(row["path"]),
        raw_query=raw_query,
        content_type=str(row.get("content_type") or ""),
        body=body,
        path_params={},
        idempotency_key=idempotency_key,
    )


def _mint_token(row: dict, jti: str) -> str:
    from app.auth.jwt import create_access_token
    from src import repositories

    person = repositories.users_repo().get_by_id(row["user_id"])
    if person is None:
        raise LookupError("owner_not_found")
    return create_access_token(
        str(person["id"]),
        str(person["email"]),
        expires_delta=EXECUTION_TOKEN_TTL,
        token_id=jti,
        extra_claims={
            "scope": "chat",
            "chat_session_id": row["chat_session_id"],
            "admin_change": row["id"],
        },
    )


def _finish(change_id: str, jti: str, **fields: Any) -> dict | None:
    repo = _repo()
    done = repo.finish(change_id, now=datetime.now(UTC), **fields)
    if done is not None:
        return done
    latest = repo.get(change_id)
    if latest is None or latest.get("state") != "approved" or latest.get("execution_jti") != jti:
        return None
    if latest.get("execution_started_at") is not None:
        return None
    if repo.claim_execution(change_id, execution_jti=jti, now=datetime.now(UTC)) is None:
        return None
    return repo.finish(change_id, now=datetime.now(UTC), **fields)


async def _replay(app: Any, row: dict, held: HeldRequest, token: str) -> httpx.Response:
    from app.api.broker import _BrokerReplayApp

    target = held.path + (f"?{held.raw_query}" if held.raw_query else "")
    headers = {"Authorization": f"Bearer {token}"}
    if held.content_type:
        headers["Content-Type"] = held.content_type
    if held.idempotency_key:
        headers["Idempotency-Key"] = held.idempotency_key
    transport = httpx.ASGITransport(app=_BrokerReplayApp(app, row["chat_session_id"]))
    async with httpx.AsyncClient(transport=transport, base_url="http://broker-replay") as client:
        with broker_replay(row["chat_session_id"]), admin_change_attribution(row["id"], row["chat_session_id"]):
            return await asyncio.wait_for(
                client.request(held.method.upper(), target, headers=headers, content=held.body or None),
                timeout=REPLAY_TIMEOUT_S,
            )


async def _conclude(row: dict, jti: str, **fields: Any) -> None:
    done = await asyncio.to_thread(_finish, row["id"], jti, **fields)
    if done is None:
        return
    status = done.get("result_status")
    ok = done.get("state") == "executed" and (status is None or int(status) < 400)
    await asyncio.to_thread(
        _audit,
        row["user_id"],
        "chat.admin_change.run",
        row,
        {
            "policy": "ask",
            "category": row.get("category"),
            "status": status,
            "route": row.get("route_template"),
            "state": done.get("state"),
        },
        "success" if ok else "error",
    )
    await asyncio.to_thread(admin_changes.publish_change, done)


async def execute(app: Any, change_id: str, execution_jti: str) -> None:
    try:
        row = await asyncio.to_thread(_repo().get, change_id)
        if row is None or row.get("state") != "approved" or row.get("execution_jti") != execution_jti:
            return
        sealed = await asyncio.to_thread(unseal_request, row)
        if sealed is None:
            await _conclude(row, execution_jti, state="failed", state_reason="request_unavailable")
            return
        raw_query, body, idempotency_key = sealed
        held = _held_from(row, raw_query, body, idempotency_key)
        if request_digest(held) != row.get("request_digest"):
            await _conclude(row, execution_jti, state="failed", state_reason="integrity")
            return
        try:
            token = await asyncio.to_thread(_mint_token, row, execution_jti)
        except Exception:
            logger.warning("admin change %s: could not mint the execution credential", change_id, exc_info=True)
            await _conclude(row, execution_jti, state="failed", state_reason="credential_unavailable")
            return
        try:
            resp = await _replay(app, row, held, token)
        except Exception:
            logger.warning("admin change %s: replay did not answer", change_id, exc_info=True)
            await _conclude(row, execution_jti, state="failed", state_reason="outcome_unknown")
            return
        cap = admin_changes.RESULT_CAP_BYTES
        latest = await asyncio.to_thread(_repo().get, change_id)
        claimed = latest is not None and latest.get("execution_started_at") is not None
        await _conclude(
            row,
            execution_jti,
            state="executed" if claimed else "failed",
            state_reason=None if claimed else "replay_refused",
            result_status=resp.status_code,
            result_content_type=resp.headers.get("content-type"),
            result=resp.content[:cap],
            result_truncated=len(resp.content) > cap,
        )
    except Exception:
        logger.exception("admin change %s: execution crashed", change_id)


def sweep(now: datetime | None = None) -> dict[str, int]:
    from src import repositories

    moment = now or datetime.now(UTC)
    repo = _repo()
    result = {"reaped": 0, "expired": 0, "orphaned": 0, "purged": 0, "orphans": 0}
    steps = (
        ("reaped", lambda: repo.reap_stale_approved(now=moment)),
        ("expired", lambda: repo.expire_due(now=moment)),
        ("orphaned", lambda: repo.expire_orphaned(now=moment)),
    )
    for key, call in steps:
        try:
            rows = call()
        except Exception:
            logger.warning("admin change sweep: %s step failed", key, exc_info=True)
            continue
        result[key] = len(rows)
        for changed in rows:
            if key == "reaped":
                _audit(
                    changed["user_id"],
                    "chat.admin_change.run",
                    changed,
                    {
                        "policy": "ask",
                        "category": changed.get("category"),
                        "status": None,
                        "route": changed.get("route_template"),
                        "state": changed.get("state"),
                        "reason": changed.get("state_reason"),
                    },
                    "error",
                )
            if key in ("expired", "orphaned"):
                _audit(
                    changed["user_id"],
                    "chat.admin_change.expire",
                    changed,
                    {"reason": changed.get("state_reason") or "timeout", "category": changed.get("category")},
                    "success",
                )
            admin_changes.publish_change(changed)
    try:
        result["purged"] = int(repo.purge(now=moment))
    except Exception:
        logger.warning("admin change sweep: purge failed", exc_info=True)
    try:
        result["orphans"] = int(repositories.chat_outside_content_repo().purge_orphans())
    except Exception:
        logger.warning("admin change sweep: orphan purge failed", exc_info=True)
    return result
