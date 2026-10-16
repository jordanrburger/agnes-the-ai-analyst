from __future__ import annotations

import json
import secrets
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from scripts.bench_memory.items import Session
from scripts.eval.arms import ChatSurface

SIDE_WORKLOADS = frozenset({"auto_title"})
FACETS_BUSY = "a facets pass is already running"
LEDGER_FLUSH_S = 35.0
TOKEN_KINDS = ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens", "cost_usd")


@dataclass(frozen=True)
class BenchUser:
    email: str
    user_id: str
    agent_id: str
    pat: str


@dataclass(frozen=True)
class Notebook:
    text: str
    all_notes_text: str
    active_notes: int
    delivered_notes: int
    shadowed_notes: int
    delivered_chars: int


class Admin:
    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request(
        self, method: str, path: str, *, token: str | None = None, timeout: float = 60.0, **kwargs: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token or self.token}"}
        response = httpx.request(method, f"{self.base_url}{path}", headers=headers, timeout=timeout, **kwargs)
        response.raise_for_status()
        return response

    def session_rows(self, session_id: str) -> list[dict]:
        params = {"session_id": session_id, "limit": 1000}
        return list(self.request("GET", "/api/admin/telemetry/llm-calls", params=params).json()["rows"])

    def session_calls(self, session_id: str) -> list[dict]:
        return [row for row in self.session_rows(session_id) if row.get("workload") not in SIDE_WORKLOADS]

    def session_models(self, session_id: str) -> list[str]:
        return turn_models(self.session_calls(session_id))

    def user_costs(self) -> dict[str, dict[str, float]]:
        body = self.request("GET", "/api/admin/telemetry/llm-cost", params={"window": "all", "by": "user"}).json()
        return {str(g.get("key")): {k: float(g.get(k) or 0) for k in TOKEN_KINDS} for g in body.get("groups", [])}

    def _create_user(self, email: str, name: str | None = None) -> str:
        existing = [u for u in self.request("GET", "/api/users").json() if u.get("email") == email]
        if existing:
            return str(existing[0]["id"])
        body = {"email": email, "name": name or email.split("@")[0]}
        return str(self.request("POST", "/api/users", json=body).json()["id"])

    def person(self, email: str, name: str | None = None) -> tuple[str, str]:
        user_id = self._create_user(email, name)
        password = secrets.token_hex(16)
        reset_url = self.request("POST", f"/api/users/{user_id}/reset-password").json()["reset_url"]
        token = parse_qs(urlparse(reset_url).query)["token"][0]
        form = {"email": email, "token": token, "password": password, "confirm_password": password}
        httpx.post(f"{self.base_url}/auth/password/reset/confirm", data=form, timeout=60.0, follow_redirects=False)
        login = self.request("POST", "/auth/password/login", json={"email": email, "password": password}).json()
        jwt = login["access_token"]
        pat = self.request("POST", "/auth/tokens", token=jwt, json={"name": "memory-bench"}).json()["token"]
        return user_id, pat

    def default_agent(self, pat: str) -> str:
        self.request("POST", "/api/chat/sessions", token=pat, json={})
        agents = self.request("GET", "/api/v1/agents", token=pat, params={"include_default": "true"}).json()
        return next(str(a["id"]) for a in agents.get("data") or [] if a.get("is_default"))

    def provision(self, email: str) -> BenchUser:
        user_id, pat = self.person(email)
        agent_id = self.default_agent(pat)
        self.request("PUT", f"/api/v1/agents/{agent_id}", token=pat, json={"memory_write_mode": "auto"})
        return BenchUser(email=email, user_id=user_id, agent_id=agent_id, pat=pat)


def turn_models(calls: list[dict]) -> list[str]:
    return sorted(
        {
            str(call.get("model_response") or call.get("model_requested"))
            for call in calls
            if call.get("workload") not in SIDE_WORKLOADS
        }
    )


def turn_failure(calls: list[dict]) -> str | None:
    turn = sorted(
        (c for c in calls if c.get("workload") not in SIDE_WORKLOADS),
        key=lambda c: (str(c.get("created_at") or ""), str(c.get("id") or "")),
    )
    if not turn or turn[-1].get("status") == "ok":
        return None
    last = turn[-1]
    return f"{last.get('status')}: {last.get('error_type') or 'no error type'} (HTTP {last.get('http_status')})"


def is_model(observed: str, pinned: str) -> bool:
    if observed == pinned:
        return True
    snapshot = observed.removeprefix(f"{pinned}-")
    return snapshot != observed and snapshot.isdigit()


def load_pool(instance_dir: Path) -> list[BenchUser]:
    path = instance_dir / "users.json"
    if not path.exists():
        return []
    return [BenchUser(**row) for row in json.loads(path.read_text())]


def provision_pool(admin: Admin, instance_dir: Path, size: int) -> list[BenchUser]:
    pool = load_pool(instance_dir)
    for index in range(len(pool), size):
        pool.append(admin.provision(f"bench-user-{index + 1}@bench.invalid"))
        if index + 1 < size:
            time.sleep(7)
    path = instance_dir / "users.json"
    path.write_text(json.dumps([asdict(u) for u in pool], indent=2))
    path.chmod(0o600)
    return pool


def relay(base_url: str, user: BenchUser, prompt: str, *, timeout_s: float) -> dict[str, Any]:
    surface = ChatSurface(base_url, "default")
    started = time.monotonic()
    result = surface.ask(prompt, token=user.pat, timeout_s=timeout_s)
    result["seconds"] = round(time.monotonic() - started, 1)
    result["session_id"] = ChatSurface._session_id(result)
    return result


def reset_notebook(agent_id: str) -> None:
    from src.repositories import agent_memories_repo

    agent_memories_repo().delete_for_agent(agent_id)


class NotebookNotDelivered(RuntimeError):
    pass


def note_ids(agent_id: str) -> set[str]:
    from src.repositories import agent_memories_repo

    return {str(note["id"]) for note in agent_memories_repo().list_for_agent(agent_id)}


def active_note_count(agent_id: str) -> int:
    from src.repositories import agent_memories_repo

    return len(agent_memories_repo().list_active(agent_id))


def backdate_notes(ids: set[str], moment: datetime) -> int:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    if not ids:
        return 0
    statement = sa.text("UPDATE agent_memories SET created_at = :moment WHERE id IN :ids").bindparams(
        sa.bindparam("ids", expanding=True)
    )
    with get_engine().begin() as conn:
        return int(conn.execute(statement, {"moment": moment, "ids": sorted(ids)}).rowcount or 0)


def next_conversation(user: BenchUser) -> Any:
    from app.chat.types import ChatSession, Surface

    return ChatSession(
        id=f"bench-read-{uuid.uuid4().hex}",
        user_email=user.email,
        surface=Surface.WEB,
        slack_channel_id=None,
        slack_thread_ts=None,
        title=None,
        started_at=datetime.now(UTC),
        last_message_at=None,
        message_count=0,
        archived=False,
        agent_id=user.agent_id,
    )


def read_notebook(user: BenchUser) -> Notebook:
    from app.api.kai import _active_notes_in_budget, _user_memory_agent, _user_memory_arcname, _user_memory_members
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS, select_in_budget
    from app.chat.user_memory_rules import render_user_memory_rules
    from src.repositories import agent_memories_repo

    session = next_conversation(user)
    agent = _user_memory_agent(session, {"id": user.user_id, "email": user.email})
    if agent is None:
        raise NotebookNotDelivered(
            f"{user.email}'s notebook does not reach a new conversation: check the chat_user_memory switch, "
            "agent profiles and Postgres app state on the bench instance"
        )
    rendered = _user_memory_members(session, agent).get(_user_memory_arcname())
    if rendered is None:
        raise NotebookNotDelivered(f"{user.email}'s agnes_memory.md was not rendered (memory off or a render error)")
    write_mode = agent.get("memory_write_mode") or "propose"
    active = agent_memories_repo().list_active(user.agent_id)
    delivered = _active_notes_in_budget(agent, session)
    shadowed = select_in_budget(active, _MEMORY_BUDGET_CHARS)[1]
    return Notebook(
        text=rendered.decode("utf-8"),
        all_notes_text=render_user_memory_rules(active, write_mode=write_mode),
        active_notes=len(active),
        delivered_notes=len(delivered),
        shadowed_notes=len(shadowed),
        delivered_chars=sum(len(str(note.get("content") or "")) for note in delivered),
    )


def session_jsonl(sid: str, session: Session, turns: list[str]) -> bytes:
    stamp = session.date.astimezone(UTC).isoformat().replace("+00:00", "Z")
    events: list[dict[str, Any]] = []
    for text in turns:
        events.append({"type": "user", "sessionId": sid, "timestamp": stamp, "message": {"role": "user", "content": text}})
        events.append(
            {
                "type": "assistant",
                "sessionId": sid,
                "timestamp": stamp,
                "message": {"role": "assistant", "content": [{"type": "text", "text": "Noted."}]},
            }
        )
    return ("\n".join(json.dumps(e) for e in events) + "\n").encode("utf-8")


def upload_session(admin: Admin, user: BenchUser, filename: str, body: bytes) -> None:
    files = {"file": (filename, body, "application/x-ndjson")}
    admin.request("POST", "/api/upload/sessions", token=user.pat, files=files)


def drain_session_analysis(admin: Admin, *, busy_wait_s: float = 10.0, max_calls: int = 200) -> None:
    for _ in range(max_calls):
        body = admin.request(
            "POST", "/api/admin/session-analysis/run", params={"corpus": "analyst"}, timeout=1800
        ).json()
        entry = next((d for d in body.get("detail") or [] if d.get("corpus") == "analyst"), None)
        if entry is None:
            raise RuntimeError(f"session analysis answered without an analyst batch: {body}")
        stats = entry.get("stats")
        if stats is None:
            if entry.get("reason") == FACETS_BUSY:
                time.sleep(busy_wait_s)
                continue
            raise RuntimeError(f"session analysis did not run: {entry.get('reason')}")
        if int(stats.get("errors") or 0) > 0:
            raise RuntimeError(f"session analysis reported errors: {stats}")
        if not int(stats.get("capped") or 0):
            return
    raise RuntimeError(f"session analysis still capped after {max_calls} calls")


def approve_pending(agent_id: str) -> int:
    from src.repositories import agent_memories_repo

    repo = agent_memories_repo()
    pending = repo.list_for_agent(agent_id, status="pending")
    for note in pending:
        repo.approve(note["id"])
    return len(pending)


def cost_delta(before: dict[str, dict[str, float]], after: dict[str, dict[str, float]], user_id: str) -> dict:
    empty = dict.fromkeys(TOKEN_KINDS, 0.0)
    b, a = before.get(user_id, empty), after.get(user_id, empty)
    return {k: round(a[k] - b[k], 6) for k in TOKEN_KINDS}


SANDBOX_NETWORK = "agnes-bench-kaisbx"


def reap_stale_sandboxes(max_age_s: float) -> int:
    import subprocess

    listing = subprocess.run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"network={SANDBOX_NETWORK}",
            "--filter",
            "name=agnes-kaisbx-",
            "--format",
            "{{.ID}}",
        ],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    removed = 0
    for container_id in listing.stdout.split():
        inspected = subprocess.run(
            ["docker", "inspect", "--format", "{{.Created}}", container_id],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        created = inspected.stdout.strip()
        if not created:
            continue
        started = datetime.fromisoformat(created[:19]).replace(tzinfo=UTC)
        if (datetime.now(UTC) - started).total_seconds() > max_age_s:
            subprocess.run(["docker", "rm", "-f", container_id], capture_output=True, timeout=60, check=False)
            removed += 1
    return removed
