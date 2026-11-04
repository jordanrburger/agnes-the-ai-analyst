from __future__ import annotations


def server_policy(*, timeout: float = 5.0) -> dict:
    from cli.config import get_token

    if not get_token():
        return {}
    try:
        from cli.client import api_get

        resp = api_get("/api/me", timeout=timeout)
        if resp.status_code != 200:
            return {}
        me = resp.json()
    except Exception:  # noqa: BLE001
        return {}
    policy = me.get("telemetry") if isinstance(me, dict) else None
    return policy if isinstance(policy, dict) else {}


def required_by_server(*, timeout: float = 5.0) -> bool | None:
    return required_in(server_policy(timeout=timeout))


def required_in(policy: dict) -> bool | None:
    required = policy.get("required")
    return required if isinstance(required, bool) else None
