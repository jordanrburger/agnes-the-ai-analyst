from __future__ import annotations

from typing import Any

import httpx

from scripts.bench_memory.agnes import is_model

GRAPH_MODE_FOR_ARM = {"A4": "all", "A4g-": "none"}


class PreflightError(RuntimeError):
    pass


def _get(client: httpx.Client, path: str) -> httpx.Response:
    try:
        return client.get(path)
    except httpx.HTTPError as exc:
        raise PreflightError(f"GET {path} failed: {exc}") from exc


def agent_by_slug(client: httpx.Client, slug: str) -> dict[str, Any]:
    resp = _get(client, "/api/v1/agents")
    if resp.status_code != 200:
        raise PreflightError(f"GET /api/v1/agents -> {resp.status_code}: {resp.text[:300]}")
    match = next((a for a in resp.json().get("data") or [] if a.get("slug") == slug), None)
    if match is None:
        raise PreflightError(f"agent {slug!r} is not visible to the persona token")
    resp = _get(client, f"/api/v1/agents/{match['id']}")
    if resp.status_code != 200:
        raise PreflightError(f"GET /api/v1/agents/{match['id']} -> {resp.status_code}: {resp.text[:300]}")
    return dict(resp.json())


def check_agent_arms(
    base_url: str,
    token: str,
    slugs: dict[str, str],
    answer_model: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    problems: list[str] = []
    with httpx.Client(
        base_url=base_url.rstrip("/"),
        headers={"Authorization": f"Bearer {token}"},
        timeout=30.0,
        transport=transport,
    ) as client:
        for arm, slug in sorted(slugs.items()):
            agent = agent_by_slug(client, slug)
            expected = GRAPH_MODE_FOR_ARM[arm]
            mode = agent.get("graph_mode")
            if mode != expected:
                problems.append(f"{arm} agent {slug!r} has graph_mode {mode!r}, needs {expected!r}")
            model = agent.get("model")
            if not model or not is_model(str(model), answer_model):
                problems.append(
                    f"{arm} agent {slug!r} pins model {model!r}, not the locked answer model {answer_model}"
                )
    if problems:
        raise PreflightError("; ".join(problems))
