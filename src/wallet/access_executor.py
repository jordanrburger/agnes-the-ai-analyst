from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx2
import jsonschema

from src.wallet import access_adapters
from src.wallet.access_network import (
    DestinationRefused,
    PinnedConnection,
    ResponseTooLarge,
    UpstreamRpcError,
    credential_scope,
    scrub,
    scrub_value,
)
from src.wallet.access_policy import AccessDenied, AuthorizationBasis, authorize_call, usable_accesses, within_reach

if TYPE_CHECKING:
    from app.api.wallet_caller import WalletCaller
    from src.wallet.access_adapters import AccessAdapter, AdapterTool

logger = logging.getLogger(__name__)

MAX_DETAIL_CHARS = 500
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")


@dataclass(frozen=True)
class AccessCallResult:
    ok: bool
    access_id: str | None
    usage_id: str | None
    text: str
    data: Any
    truncated: bool
    error: str | None
    detail: str | None = None


@dataclass(frozen=True)
class _Prepared:
    access: dict
    credential_id: str
    token: str
    secrets: tuple[str, ...]
    usage_id: str


class _Refused(Exception):
    def __init__(self, code: str, access_id: str | None = None, usage_id: str | None = None):
        super().__init__(code)
        self.code = code
        self.access_id = access_id
        self.usage_id = usage_id


def _repo() -> Any:
    from src.repositories import wallet_access_repo

    return wallet_access_repo()


def _setting(key: str) -> int:
    return int(access_adapters.access_setting(key))


def _refused(code: str, access_id: str | None = None, usage_id: str | None = None) -> AccessCallResult:
    return AccessCallResult(
        ok=False, access_id=access_id, usage_id=usage_id, text="", data=None, truncated=False, error=code
    )


def _basis_payload(basis: AuthorizationBasis | None) -> dict:
    if basis is None:
        return {}
    return {"kind": basis.kind, "group_ids": sorted(basis.group_ids)}


def _usage_fields(
    access: dict,
    tool: AdapterTool,
    caller: WalletCaller,
    reported_transport: str | None,
    basis: AuthorizationBasis | None,
    credential_id: str | None = None,
    purchase_id: str | None = None,
) -> dict:
    return {
        "access_id": access["id"],
        "credential_id": credential_id,
        "purchase_id": purchase_id,
        "mcp_source_id": access.get("mcp_source_id"),
        "tool": tool.exposed_name,
        "caller_user_id": caller.user_id,
        "agent_id": caller.agent_id,
        "funding_user_id": caller.funding_user_id,
        "session_id": caller.session_id,
        "turn_id": caller.turn_id,
        "credential_kind": caller.credential_kind,
        "reported_transport": reported_transport,
        "authorization_basis": _basis_payload(basis),
    }


def _resolve_access(adapter: AccessAdapter, caller: WalletCaller, access_id: str | None) -> dict:
    if access_id is not None:
        access = _repo().get_access(access_id)
        if access is None or access["adapter"] != adapter.key:
            raise _Refused("access_not_found")
        return access
    usable = usable_accesses(caller, adapter.key)
    if not usable:
        raise _Refused("no_purchased_access")
    return usable[0]


def _read_secret(name: str) -> str | None:
    from src.repositories import system_secrets_repo

    value = system_secrets_repo().get(name)
    return value if isinstance(value, str) and value else None


def _purchase_id(credential_id: str) -> str | None:
    from src.repositories import wallet_repo

    purchase = wallet_repo().purchase_for_credential(credential_id)
    return str(purchase["id"]) if purchase else None


def _prepare(
    adapter: AccessAdapter,
    tool: AdapterTool,
    caller: WalletCaller,
    access_id: str | None,
    reported_transport: str | None,
    finance_test: bool = False,
) -> _Prepared:
    from app.api.mcp_policy import RateLimited, check_rate_limit
    from src.repositories.wallet_access_pg import credential_secret_name

    access = _resolve_access(adapter, caller, access_id)
    repo = _repo()

    def deny(code: str, basis: AuthorizationBasis | None = None) -> _Refused:
        usage_id = repo.record_denied(error_code=code, **_usage_fields(access, tool, caller, reported_transport, basis))
        return _Refused(code, access["id"], usage_id)

    try:
        basis = authorize_call(access, caller, datetime.now(UTC), finance_test=finance_test)
    except AccessDenied as exc:
        if access_id is not None and not finance_test and not within_reach(access, caller):
            raise _Refused("access_not_found") from None
        raise deny(exc.code) from None
    try:
        check_rate_limit(
            f"purchased:{access['id']}",
            str(caller.funding_user_id),
            _setting("access_rate_limit_per_minute"),
        )
    except RateLimited:
        raise deny("rate_limited", basis) from None
    credential = repo.active_credential(access["id"])
    token = _read_secret(credential_secret_name(credential["id"])) if credential else None
    if credential is None or token is None:
        raise deny("credential_unavailable", basis)
    secrets = [token]
    for name in repo.scrub_set(access["id"], datetime.now(UTC)):
        value = _read_secret(name)
        if value is not None and value not in secrets:
            secrets.append(value)
    usage_id = repo.start_usage(
        **_usage_fields(
            access,
            tool,
            caller,
            reported_transport,
            basis,
            credential_id=credential["id"],
            purchase_id=_purchase_id(credential["id"]),
        )
    )
    return _Prepared(access, credential["id"], token, tuple(secrets), usage_id)


def _revalidate(access_id: str, credential_id: str, caller: WalletCaller, finance_test: bool = False) -> None:
    repo = _repo()
    access = repo.get_access(access_id)
    if access is None:
        raise AccessDenied("access_not_found")
    authorize_call(access, caller, datetime.now(UTC), finance_test=finance_test)
    active = repo.active_credential(access_id)
    if active is None or active["id"] != credential_id:
        raise AccessDenied("credential_unavailable")


def _finish(usage_id: str, outcome: str, code: str | None) -> None:
    try:
        finished = _repo().finish_usage(usage_id, outcome, code, datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "purchased access usage left for the reconciler (%s)", type(exc).__name__, extra={"usage_id": usage_id}
        )
        return
    if not finished:
        logger.warning(
            "purchased access usage already closed by the reconciler, outcome %s not recorded",
            outcome,
            extra={"usage_id": usage_id},
        )


def _cut_text(text: str, limit: int) -> tuple[str, bool]:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode("utf-8", errors="ignore"), True


def _shape_result(text: str, data: Any, secrets: tuple[str, ...]) -> tuple[str, Any, bool]:
    limit = _setting("access_max_result_bytes")
    clean_text, cut = _cut_text(str(scrub_value(text or "", secrets)), limit)
    clean_data = scrub_value(data, secrets)
    if clean_data is not None and len(json.dumps(clean_data, default=str).encode("utf-8")) > limit:
        clean_data = None
        cut = True
    return clean_text, clean_data, cut


def _detail(message: object, secrets: tuple[str, ...]) -> str:
    text = _CONTROL_CHARS.sub("", scrub(str(message), secrets))
    return scrub(text, secrets)[:MAX_DETAIL_CHARS]


def _call_timeout() -> int:
    unknown_after = _setting("access_usage_unknown_after_seconds")
    margin = max(10, unknown_after // 10)
    return max(1, min(_setting("access_call_timeout_seconds"), unknown_after - margin))


def _classify(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, AccessDenied):
        return "denied", exc.code
    if isinstance(exc, TimeoutError):
        return "timeout", "timeout"
    if isinstance(exc, DestinationRefused):
        return "upstream_error", "destination_refused"
    if isinstance(exc, ResponseTooLarge):
        return "upstream_error", "response_too_large"
    return "upstream_error", "upstream_error"


def _log(prepared: _Prepared, tool: AdapterTool, outcome: str, exc: BaseException | None = None) -> None:
    logger.info(
        "purchased access call %s %s%s",
        tool.exposed_name,
        outcome,
        f" ({type(exc).__name__})" if exc is not None else "",
        extra={
            "access_id": prepared.access["id"],
            "usage_id": prepared.usage_id,
            "credential_id": prepared.credential_id,
        },
    )


async def execute(
    exposed_tool: str,
    arguments: dict | None,
    caller: WalletCaller,
    *,
    access_id: str | None = None,
    reported_transport: str | None = None,
    inner: httpx2.AsyncBaseTransport | None = None,
    finance_test: bool = False,
) -> AccessCallResult:
    from connectors.mcp.client import call_tool_async

    found = access_adapters.adapter_tool(exposed_tool)
    if found is None:
        return _refused("access_tool_unknown")
    adapter, tool = found
    if not adapter.allows_upstream(tool.upstream_name):
        return _refused("access_tool_unknown")
    if finance_test and tool.mutating:
        return _refused("access_tool_not_testable")
    args = dict(arguments or {})
    embedded_id = args.pop("access_id", None)
    if access_id is None and isinstance(embedded_id, str) and embedded_id:
        access_id = embedded_id
    if finance_test and access_id is None:
        return _refused("access_not_found")
    try:
        jsonschema.validate(args, tool.input_schema)
    except jsonschema.ValidationError:
        return _refused("invalid_arguments")
    preparing = asyncio.ensure_future(
        asyncio.to_thread(_prepare, adapter, tool, caller, access_id, reported_transport, finance_test)
    )
    try:
        prepared = await asyncio.shield(preparing)
    except _Refused as refused:
        return _refused(refused.code, refused.access_id, refused.usage_id)
    except asyncio.CancelledError:
        await asyncio.wait({preparing})
        if not preparing.cancelled() and preparing.exception() is None:
            _finish(preparing.result().usage_id, "cancelled", "cancelled")
        raise

    access_key = prepared.access["id"]

    async def before_call() -> None:
        await asyncio.to_thread(_revalidate, access_key, prepared.credential_id, caller, finance_test)

    timeout_s = _call_timeout()
    pinned = PinnedConnection(
        adapter.mcp_endpoint,
        prepared.token,
        timeout_s,
        _setting("access_max_receive_bytes"),
    )
    try:
        with credential_scope(prepared.secrets):
            result = await asyncio.wait_for(
                call_tool_async(
                    {"id": prepared.access.get("mcp_source_id")},
                    tool.upstream_name,
                    args,
                    pinned=pinned,
                    inner=inner,
                    before_call=before_call,
                ),
                timeout_s,
            )
    except asyncio.CancelledError:
        _finish(prepared.usage_id, "cancelled", "cancelled")
        _log(prepared, tool, "cancelled")
        raise
    except Exception as exc:  # noqa: BLE001
        outcome, code = _classify(exc)
        await asyncio.to_thread(_finish, prepared.usage_id, outcome, code)
        _log(prepared, tool, outcome, exc)
        failed = _refused(code, access_key, prepared.usage_id)
        if isinstance(exc, UpstreamRpcError):
            return replace(failed, detail=_detail(exc.detail, prepared.secrets))
        return failed
    result_code: str | None = "upstream_error" if result.is_error else None
    result_outcome = "upstream_error" if result.is_error else "ok"
    await asyncio.to_thread(_finish, prepared.usage_id, result_outcome, result_code)
    _log(prepared, tool, result_outcome)
    text, data, truncated = _shape_result(result.text, result.data, prepared.secrets)
    return AccessCallResult(
        ok=not result.is_error,
        access_id=access_key,
        usage_id=prepared.usage_id,
        text=text,
        data=data,
        truncated=truncated,
        error=result_code,
    )
