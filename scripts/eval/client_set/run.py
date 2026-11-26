from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from scripts.eval.arms import AgentSurface, ArmExecutionError, ChatSurface, InteractiveChatSurface, JobFailed
from scripts.eval.client_set.spec import Check, QuestionSet
from scripts.eval.question_choice import offered_label

ATTEMPTS = "attempts.jsonl"
MANIFEST = "manifest.json"

SurfaceFactory = Callable[[Check], AgentSurface]
RESTART_WAITS_S = (20.0, 40.0, 60.0)


def _retryable(row: dict[str, Any]) -> str | None:
    error = row.get("error") or ""
    if "-> 503" in error and "server_upgrading" in error:
        return "instance is restarting"
    if "-> 429" in error and "concurrency_cap" in error:
        return "caller has too many running conversations"
    if "-> 502" in error and '"rate_limited"' in error:
        return "caller is sending messages too quickly"
    if "-> 502" in error and "concurrent E2B sandboxes" in error:
        return "instance has no free sandbox"
    return None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def responder_for(check: Check) -> Callable[[list[dict[str, Any]]], dict[str, str] | None]:
    def respond(questions: list[dict[str, Any]]) -> dict[str, str] | None:
        if not check.replies:
            return None
        say = check.replies[0].say
        answers = {}
        for q in questions:
            text = q.get("question")
            if isinstance(text, str):
                answers[text] = offered_label(q, say) or say
        return answers or None

    return respond


def default_surfaces(base_url: str, agent_override: str | None) -> SurfaceFactory:
    def make(check: Check) -> AgentSurface:
        agent = agent_override or check.agent
        if check.interactive:
            return InteractiveChatSurface(base_url, agent, responder=responder_for(check))
        return ChatSurface(base_url, agent)

    return make


def instance_version(base_url: str, token: str) -> dict[str, Any] | None:
    try:
        resp = httpx.get(
            f"{base_url.rstrip('/')}/api/version", headers={"Authorization": f"Bearer {token}"}, timeout=15.0
        )
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    body = resp.json()
    return body if isinstance(body, dict) else None


def load_attempts(out_dir: Path) -> list[dict[str, Any]]:
    path = out_dir / ATTEMPTS
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _usage_cost(raw: dict[str, Any]) -> float | None:
    for container in (raw, raw.get("result") if isinstance(raw.get("result"), dict) else None):
        if not isinstance(container, dict):
            continue
        usage = container.get("usage")
        if isinstance(usage, dict):
            for key in ("cost_usd", "total_cost_usd", "cost"):
                if isinstance(usage.get(key), (int, float)):
                    return float(usage[key])
    return None


def _tool_calls(surface: AgentSurface, result: dict[str, Any], token: str, timeout_s: float) -> list[dict] | None:
    try:
        calls = surface.fetch_tool_calls(result, token=token, timeout_s=timeout_s)
    except Exception:  # noqa: BLE001
        return None
    if calls is None:
        return None
    return [{"name": c.name, "ordinal": c.ordinal, "arguments": c.arguments} for c in calls]


@dataclass
class AskPlan:
    qs: QuestionSet
    checks: list[Check]
    base_url: str
    token: str
    out_dir: Path
    timeout_s: float = 300.0
    repeats: int | None = None
    max_usd: float | None = None
    agent_override: str | None = None
    pause_s: float = 0.0


def run_attempt(surface: AgentSurface, check: Check, repeat: int, plan: AskPlan) -> dict[str, Any]:
    started = time.monotonic()
    row: dict[str, Any] = {
        "set_id": plan.qs.id,
        "set_sha256": plan.qs.sha256,
        "check_id": check.id,
        "repeat": repeat,
        "agent": plan.agent_override or check.agent,
        "surface": type(surface).__name__,
        "started_at": _now(),
        "answer": None,
        "asked": [],
        "replies": [],
        "session_id": None,
        "tool_calls": None,
        "cost_usd": None,
        "error": None,
        "error_code": None,
    }
    try:
        result = surface.ask(check.question, token=plan.token, timeout_s=plan.timeout_s)
    except JobFailed as exc:
        row.update(error=str(exc)[:500], error_code=exc.code, session_id=exc.session_id)
    except ArmExecutionError as exc:
        partial = getattr(exc, "result", None)
        row.update(error=str(exc)[:500])
        if isinstance(partial, dict):
            row["answer"] = partial.get("answer")
    except httpx.HTTPError as exc:
        row.update(error=f"http: {exc}"[:500])
    else:
        raw = result.get("raw") or {}
        row["answer"] = result.get("answer")
        row["session_id"] = surface.session_id(result)
        row["asked"] = [
            str(q.get("question"))
            for event in raw.get("questions") or []
            for q in event.get("questions") or []
            if isinstance(q, dict)
        ]
        row["replies"] = raw.get("replies") or []
        row["cost_usd"] = _usage_cost(raw)
        row["tool_calls"] = _tool_calls(surface, result, plan.token, min(plan.timeout_s, 60.0))
    row["latency_s"] = round(time.monotonic() - started, 1)
    return row


def ask_set(plan: AskPlan, surfaces: SurfaceFactory, log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    plan.out_dir.mkdir(parents=True, exist_ok=True)
    done = {(a["check_id"], a["repeat"]) for a in load_attempts(plan.out_dir) if a.get("error") is None}
    manifest_path = plan.out_dir / MANIFEST
    if not manifest_path.exists():
        manifest = {
            "set_id": plan.qs.id,
            "set_title": plan.qs.title,
            "set_version": plan.qs.version,
            "set_sha256": plan.qs.sha256,
            "set_path": str(plan.qs.path),
            "base_url": plan.base_url,
            "agent_override": plan.agent_override,
            "started_at": _now(),
            "instance_version": instance_version(plan.base_url, plan.token),
            "checks": [c.id for c in plan.checks],
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str))
    total = sum(plan.repeats or c.repeats for c in plan.checks)
    log(f"[client_set] {len(plan.checks)} checks, {total} attempts, one at a time, against {plan.base_url}")
    spent = 0.0
    new_rows: list[dict[str, Any]] = []
    with (plan.out_dir / ATTEMPTS).open("a") as sink:
        for check in plan.checks:
            surface = surfaces(check)
            for repeat in range(1, (plan.repeats or check.repeats) + 1):
                if (check.id, repeat) in done:
                    continue
                if plan.max_usd is not None and spent >= plan.max_usd:
                    log(f"[client_set] stopped: known spend ${spent:.2f} reached --max-usd {plan.max_usd}")
                    return new_rows
                row = run_attempt(surface, check, repeat, plan)
                for wait in RESTART_WAITS_S:
                    reason = _retryable(row)
                    if reason is None:
                        break
                    log(f"[client_set] {check.id} #{repeat}: {reason}, retrying in {wait:.0f}s")
                    time.sleep(wait)
                    row = run_attempt(surface, check, repeat, plan)
                spent += row.get("cost_usd") or 0.0
                sink.write(json.dumps(row, default=str) + "\n")
                sink.flush()
                new_rows.append(row)
                state = "error: " + row["error"] if row["error"] else f"{row['latency_s']}s"
                log(f"[client_set] {check.id} #{repeat}: {state}")
                if plan.pause_s:
                    time.sleep(plan.pause_s)
    return new_rows
