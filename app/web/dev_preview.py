from __future__ import annotations

from fastapi import Request

DEV_PREVIEW_MODES = ("member", "admin", "empty", "newcomer", "tools")

DEV_PREVIEW_ORDER = ("empty", "member", "newcomer", "tools")


def dev_preview_tokens(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    parts = {p.strip() for p in value.split(",")}
    return tuple(t for t in DEV_PREVIEW_ORDER if t in parts)


def dev_preview_enabled() -> bool:
    from app.auth.dependencies import is_local_dev_mode

    return is_local_dev_mode()


def resolve_dev_preview(request: Request) -> str | None:
    if not dev_preview_enabled():
        return None
    raw = request.query_params.get("preview")
    if not raw:
        return None
    known = {p.strip() for p in raw.split(",")} & set(DEV_PREVIEW_MODES)
    forced = dev_preview_tokens(",".join(known))
    return ",".join(forced) or None
