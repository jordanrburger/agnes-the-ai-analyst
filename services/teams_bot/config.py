from __future__ import annotations

from dataclasses import dataclass

TEAMS_APP_TYPES: tuple[str, ...] = ("SingleTenant", "MultiTenant")
MESSAGING_ENDPOINT_PATH = "/api/teams/messages"


@dataclass(frozen=True)
class TeamsSettings:
    app_id: str
    tenant_id: str
    app_type: str

    @property
    def complete(self) -> bool:
        return bool(self.app_id and self.tenant_id)


def teams_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("teams_bot"))


def _text(key: str) -> str:
    from app.instance_config import get_value

    return str(get_value("teams", key, default="") or "").strip()


def teams_settings() -> TeamsSettings:
    app_type = _text("app_type")
    return TeamsSettings(
        app_id=_text("app_id"),
        tenant_id=_text("tenant_id"),
        app_type=app_type if app_type in TEAMS_APP_TYPES else "SingleTenant",
    )


def messaging_endpoint(public_base: str) -> str:
    return f"{public_base.rstrip('/')}{MESSAGING_ENDPOINT_PATH}"
