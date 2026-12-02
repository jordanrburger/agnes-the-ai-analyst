from __future__ import annotations

import re
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import api_seed
from client import Api, ApiError
from world import ago

JOURNEYS = ("artifacts", "agents", "inbox")
RUN_STATUSES = ("succeeded", "succeeded", "succeeded", "failed", "succeeded", "needs_attention")


def _titles(spec: dict[str, Any]) -> list[str]:
    return [spec["title"].format(n=n) for n in range(1, spec["count"] + 1)]


def add_artifacts(api: Api, spec: dict[str, Any]) -> int:
    existing = api_seed.artifacts_by_title(api)
    made = 0
    for n, title in enumerate(_titles(spec), start=1):
        if title in existing:
            continue
        created = api.post(
            "/api/artifacts",
            {
                "title": title,
                "instance_audience": "everyone",
                "markdown": f"# {title}\n\nWeekly figures for store {n:02d}: revenue, visitors and stock-outs.\n",
            },
        )
        api.put(f"/api/artifacts/{created['id']}/tags", {"tags": [spec["tag"]]})
        made += 1
    return made


def remove_artifacts(api: Api, spec: dict[str, Any]) -> int:
    existing = api_seed.artifacts_by_title(api, tag=spec["tag"])
    gone = 0
    for title in _titles(spec):
        row = existing.get(title)
        if row is None:
            continue
        api.delete(f"/api/artifacts/{row['id']}")
        api.delete(f"/api/artifacts/{row['id']}/purge")
        gone += 1
    return gone


def _helper_slugs(spec: dict[str, Any]) -> list[tuple[str, str]]:
    return [(spec["agent_slug"].format(n=n), spec["agent_name"].format(n=n)) for n in range(1, spec["agents"] + 1)]


def _by_name(api: Api) -> dict[str, dict[str, Any]]:
    return {a["name"]: a for a in api_seed.agents_by_slug(api).values()}


def _create_agent(api: Api, body: dict[str, Any]) -> dict[str, Any]:
    for attempt in range(1, 10):
        slug = body["slug"] if attempt == 1 else f"{body['slug']}-{attempt}"
        try:
            return dict(api.post("/api/v1/agents", {**body, "slug": slug}))
        except ApiError as exc:
            if exc.status != 409:
                raise
    raise RuntimeError(f"no free slug for {body['slug']}; run reset-demo.sh")


def add_agents(api: Api, spec: dict[str, Any], admin: dict[str, Any]) -> int:
    from src.repositories import agent_runs_repo

    existing = _by_name(api)
    made = 0
    for slug, name in _helper_slugs(spec):
        if name not in existing:
            _create_agent(api, {"name": name, "slug": slug, "role": "Answers one team's routine questions."})
            made += 1
    body = {
        "slug": spec["slug"],
        "name": spec["name"],
        "role": "Posts the daily KPI digest; it has run many times.",
        "instructions": "Summarise yesterday's revenue, margin and stock-outs in five lines.",
    }
    row = existing.get(spec["name"]) or _create_agent(api, body)
    digest = api_seed.agent(
        api,
        {
            **body,
            "slug": row["slug"],
            "schedules": [
                {
                    "key": "daily",
                    "name": "Daily KPI digest",
                    "schedule": "daily 06:30",
                    "prompt": "Post the KPI digest.",
                }
            ],
        },
        {row["slug"]: row},
    )
    runs = agent_runs_repo()
    for n in range(1, spec["runs"] + 1):
        run_id = f"demo-many-{digest['id']}-{n:03d}"
        if runs.get(run_id) is not None:
            continue
        status = RUN_STATUSES[n % len(RUN_STATUSES)]
        started = ago(f"{n * 6}h")
        runs.open_run(
            id=run_id,
            agent_id=digest["id"],
            owner_user_id=admin["id"],
            trigger_kind="schedule",
            prompt="Post the KPI digest.",
            trigger_ref=digest["schedules"]["daily"],
            started_at=started,
        )
        runs.mark_running(run_id)
        runs.close_run(
            run_id,
            status,
            finished_at=started + timedelta(minutes=2),
            summary=None if status == "failed" else f"Digest {n}: revenue EUR {250 + n} k, margin 41 %, 9 stock-outs.",
            error_code="job_failed" if status == "failed" else None,
            error_message="The warehouse did not answer in time." if status == "failed" else None,
            attention_reason="A tool call was refused while nobody could approve it."
            if status == "needs_attention"
            else None,
            report_kind={"failed": "problem", "needs_attention": "question"}.get(status, "findings"),
            headline=None if status == "failed" else f"KPI digest {n}",
        )
        made += 1
    return made


def remove_agents(api: Api, spec: dict[str, Any]) -> int:
    existing = _by_name(api)
    gone = 0
    for slug, name in [(spec["slug"], spec["name"]), *_helper_slugs(spec)]:
        row = existing.get(name)
        if row is not None and re.fullmatch(rf"{re.escape(slug)}(-\d+)?", row["slug"]):
            api.delete(f"/api/v1/agents/{quote(row['id'])}")
            gone += 1
    return gone


def _inbox_keys(spec: dict[str, Any]) -> list[str]:
    return [spec["key"].format(n=n) for n in range(1, spec["count"] + 1)]


def add_inbox(spec: dict[str, Any], admin: dict[str, Any]) -> int:
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    made = 0
    for n, key in enumerate(_inbox_keys(spec), start=1):
        if inbox.by_event_key(admin["id"], key) is not None:
            continue
        made += bool(
            inbox.add(
                user_id=admin["id"],
                kind=spec["kind"],
                title=spec["title"].format(n=n),
                body=spec["body"],
                event_key=key,
                url=spec["url"],
                target_type=spec["target_type"],
                target_id=key,
                visible_after=ago(f"{n}h"),
            )
        )
    return made


def remove_inbox(api: Api, spec: dict[str, Any], admin: dict[str, Any]) -> int:
    from src.repositories import notifications_inbox_repo

    inbox = notifications_inbox_repo()
    gone = 0
    for key in _inbox_keys(spec):
        row = inbox.by_event_key(admin["id"], key)
        if row is not None:
            api.delete(f"/api/notifications/{quote(str(row['id']))}")
            gone += 1
    return gone


def apply(api: Api, world: dict[str, Any], journey: str, add: bool, admin: dict[str, Any]) -> int:
    spec = world["many"][journey]
    if journey == "artifacts":
        return add_artifacts(api, spec) if add else remove_artifacts(api, spec)
    if journey == "inbox":
        return add_inbox(spec, admin) if add else remove_inbox(api, spec, admin)
    return add_agents(api, spec, admin) if add else remove_agents(api, spec)
