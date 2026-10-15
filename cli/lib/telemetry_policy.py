from __future__ import annotations


def required_by_server(*, timeout: float = 5.0) -> bool | None:
    from cli.config import get_token

    if not get_token():
        return None
    try:
        from cli.client import api_get

        resp = api_get("/api/me", timeout=timeout)
        if resp.status_code != 200:
            return None
        me = resp.json()
    except Exception:  # noqa: BLE001
        return None
    policy = me.get("telemetry") if isinstance(me, dict) else None
    required = policy.get("required") if isinstance(policy, dict) else None
    return required if isinstance(required, bool) else None
