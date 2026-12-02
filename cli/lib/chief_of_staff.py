from __future__ import annotations

from pathlib import Path
from typing import Any

import typer

from cli.client import api_get

_NO_COS = {
    "chief_of_staff_disabled": (
        "This instance has no Chief of Staff for you (an admin turns on the `chief_of_staff` switch). "
        'Name an agent instead, for example: agnes agent ask <slug> "<question>" (see `agnes agent list`).'
    ),
    "chief_of_staff_not_available": (
        "You have no Chief of Staff on this instance (a service account, or a person outside the personal "
        'agent audience). Name an agent instead: agnes agent ask <slug> "<question>".'
    ),
}


def _detail(resp: Any) -> dict[str, Any]:
    try:
        body = resp.json()
    except ValueError:
        return {}
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, dict) else {}


def fail(resp: Any) -> None:
    detail = _detail(resp)
    message = _NO_COS.get(str(detail.get("code") or "")) or detail.get("message")
    if message is None:
        message = f"Could not reach your Chief of Staff (HTTP {resp.status_code}): {resp.text or 'no detail'}"
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(1)


def chief_of_staff() -> dict[str, Any]:
    resp = api_get("/api/v1/me/chief-of-staff")
    if resp.status_code != 200:
        fail(resp)
    return resp.json()


def _default_slug() -> str | None:
    resp = api_get("/api/v1/agents")
    if resp.status_code != 200:
        return None
    body = resp.json()
    rows = body.get("data") if isinstance(body, dict) else body
    for row in rows or []:
        if isinstance(row, dict) and row.get("is_default"):
            return str(row.get("slug") or row["id"])
    return None


def _needs_postgres(resp: Any) -> bool:
    if resp.status_code != 501:
        return False
    try:
        body = resp.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("error") == "requires_postgres_backend"


def chief_of_staff_slug() -> str:
    resp = api_get("/api/v1/me/chief-of-staff")
    if resp.status_code == 200:
        body = resp.json()
        return str(body.get("slug") or body["id"])
    if str(_detail(resp).get("code") or "") in _NO_COS or _needs_postgres(resp):
        slug = _default_slug()
        if slug:
            return slug
    fail(resp)
    raise AssertionError("unreachable")


def import_guide() -> str:
    return (Path(__file__).parent.parent / "templates" / "chief_of_staff_import.md").read_text(encoding="utf-8").strip()
