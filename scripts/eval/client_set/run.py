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
from scripts.eval.tool_chain import extract_tool_calls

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


def _usage(raw: dict[str, Any]) -> dict[str, Any] | None:
    for container in (raw, raw.get("result") if isinstance(raw.get("result"), dict) else None):
        if isinstance(container, dict) and isinstance(container.get("usage"), dict):
            return dict(container["usage"])
    return None


class RunConflict(Exception):
    pass


def check_run_identity(plan: AskPlan) -> None:
    path = plan.out_dir / MANIFEST
    if not path.exists():
        return
    before = json.loads(path.read_text())
    now = {"set_sha256": plan.qs.sha256, "base_url": plan.base_url, "agent_override": plan.agent_override}
    changed = [k for k, v in now.items() if before.get(k) != v]
    if changed:
        raise RunConflict(
            f"{plan.out_dir} holds a run with a different {', '.join(changed)}; use a new --out directory"
        )


def _tool_calls(surface: AgentSurface, result: dict[str, Any], token: str, timeout_s: float) -> list[dict] | None:
    try:
        calls = surface.fetch_tool_calls(result, token=token, timeout_s=timeout_s)
    except Exception:  # noqa: BLE001
        return None
    return None if calls is None else _call_rows(calls)


def _call_rows(calls: list[Any]) -> list[dict]:
    return [{"name": c.name, "ordinal": c.ordinal, "arguments": c.arguments} for c in calls]


def _transcript_calls(messages: list[dict[str, Any]]) -> list[dict] | None:
    try:
        return _call_rows(extract_tool_calls(messages))
    except Exception:  # noqa: BLE001
        return None


def _sources(surface: AgentSurface, result: dict[str, Any], token: str, timeout_s: float) -> dict | None:
    try:
        return surface.fetch_sources(result, token=token, timeout_s=timeout_s)
    except Exception:  # noqa: BLE001
        return None


@dataclass
class AskPlan:
    qs: QuestionSet
    checks: list[Check]
    base_url: str
    token: str
    out_dir: Path
    timeout_s: float = 300.0
    repeats: int | None = None
    agent_override: str | None = None
    pause_s: float = 0.0
    handoff_wait_s: float = 300.0


HANDOFF_TOOLS = ("message_agent",)
HANDOFF_POLL_S = 10.0


def _handed_off(row: dict[str, Any]) -> bool:
    return any(str(c.get("name", "")).rsplit("__", 1)[-1] in HANDOFF_TOOLS for c in row.get("tool_calls") or [])


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def _answered_after_reply(messages: list[dict[str, Any]]) -> bool:
    roles = [m.get("role") for m in messages]
    if "assistant" not in roles or roles[-1] != "assistant":
        return False
    return "user" in roles[roles.index("assistant") + 1 :]


def _delegated_seconds(messages: list[dict[str, Any]]) -> float | None:
    first = next(m for m in messages if m.get("role") == "assistant")
    try:
        started, ended = (datetime.fromisoformat(m["created_at"]) for m in (first, messages[-1]))
        return (ended - started).total_seconds()
    except (KeyError, TypeError, ValueError):
        return None


def _session_messages(base_url: str, token: str, session_id: str) -> list[dict[str, Any]]:
    path = f"{base_url.rstrip('/')}/api/chat/sessions/{session_id}/messages"
    params: dict[str, Any] = {"limit": 500}
    out: list[dict[str, Any]] = []
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=30.0) as client:
        while True:
            resp = client.get(path, params=params)
            resp.raise_for_status()
            body = resp.json()
            out += body.get("messages") or []
            if not body.get("next_cursor"):
                return out
            params = {"limit": 500, "cursor": body["next_cursor"]}


def await_handoff(
    row: dict[str, Any],
    plan: AskPlan,
    fetch: Callable[[str], list[dict[str, Any]]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if plan.handoff_wait_s <= 0 or row.get("error") or not row.get("session_id") or not _handed_off(row):
        return row
    session_id = str(row["session_id"])
    read = fetch or (lambda sid: _session_messages(plan.base_url, plan.token, sid))
    started = time.monotonic()
    seen = None
    while time.monotonic() - started < plan.handoff_wait_s:
        try:
            messages = read(session_id)
        except httpx.HTTPError:
            messages = []
        if _answered_after_reply(messages):
            if seen == len(messages):
                row["first_answer"] = row.get("answer")
                row["answer"] = _text(messages[-1].get("content"))
                row["sources"] = messages[-1].get("sources")
                row["tool_calls"] = _transcript_calls(messages)
                row["usage"] = None
                delegated, asked_s = _delegated_seconds(messages), row.get("latency_s")
                row["latency_s"] = None if delegated is None or asked_s is None else round(asked_s + delegated, 1)
                row["handoff"] = {"replied": True, "waited_s": round(time.monotonic() - started, 1)}
                return row
            seen = len(messages)
        sleep(HANDOFF_POLL_S)
    row["handoff"] = {"replied": False, "waited_s": round(time.monotonic() - started, 1)}
    return row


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
        "sources": None,
        "usage": None,
        "error": None,
        "error_code": None,
    }
    answered = None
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
        answered = time.monotonic()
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
        row["usage"] = _usage(raw)
        row["tool_calls"] = _tool_calls(surface, result, plan.token, min(plan.timeout_s, 60.0))
        row["sources"] = _sources(surface, result, plan.token, min(plan.timeout_s, 60.0))
    row["latency_s"] = round((answered or time.monotonic()) - started, 1)
    return row


def ask_set(plan: AskPlan, surfaces: SurfaceFactory, log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    check_run_identity(plan)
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
            "repeats": {c.id: plan.repeats or c.repeats for c in plan.checks},
            "started_at": _now(),
            "instance_version": instance_version(plan.base_url, plan.token),
            "checks": [c.id for c in plan.checks],
        }
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str))
    total = sum(plan.repeats or c.repeats for c in plan.checks)
    log(f"[client_set] {len(plan.checks)} checks, {total} attempts, one at a time, against {plan.base_url}")
    new_rows: list[dict[str, Any]] = []
    with (plan.out_dir / ATTEMPTS).open("a") as sink:
        for check in plan.checks:
            surface = surfaces(check)
            for repeat in range(1, (plan.repeats or check.repeats) + 1):
                if (check.id, repeat) in done:
                    continue
                row = run_attempt(surface, check, repeat, plan)
                for wait in RESTART_WAITS_S:
                    reason = _retryable(row)
                    if reason is None:
                        break
                    log(f"[client_set] {check.id} #{repeat}: {reason}, retrying in {wait:.0f}s")
                    time.sleep(wait)
                    row = run_attempt(surface, check, repeat, plan)
                if _handed_off(row) and plan.handoff_wait_s > 0:
                    log(f"[client_set] {check.id} #{repeat}: handed to another agent, waiting for its answer")
                row = await_handoff(row, plan)
                sink.write(json.dumps(row, default=str) + "\n")
                sink.flush()
                new_rows.append(row)
                state = "error: " + row["error"] if row["error"] else f"{row['latency_s']}s"
                log(f"[client_set] {check.id} #{repeat}: {state}")
                if plan.pause_s:
                    time.sleep(plan.pause_s)
    return new_rows
