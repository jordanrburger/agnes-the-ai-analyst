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

from scripts.eval.arms import ChatSurface

SIDE_WORKLOADS = frozenset({"auto_title"})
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


def _notebook_reader(agent_id: str) -> Any:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id)
    return MemoryReader.notebook_of_user(str(agent["owner_user_id"]))


def reset_notebook(agent_id: str) -> None:
    from src.repositories import memory_notes_repo

    reader = _notebook_reader(agent_id)
    notes = memory_notes_repo()
    for note in notes.list(reader=reader):
        notes.erase(str(note["id"]), reader=reader)


class NotebookNotDelivered(RuntimeError):
    pass


def note_ids(agent_id: str) -> set[str]:
    from src.repositories import memory_notes_repo

    return {str(note["id"]) for note in memory_notes_repo().list(reader=_notebook_reader(agent_id))}


def active_note_count(agent_id: str) -> int:
    from src.repositories import memory_notes_repo

    return len(memory_notes_repo().list_active(reader=_notebook_reader(agent_id)))


def backdate_notes(ids: set[str], moment: datetime) -> int:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    if not ids:
        return 0
    items = sa.text("UPDATE memory_items SET created_at = :moment WHERE id IN :ids").bindparams(
        sa.bindparam("ids", expanding=True)
    )
    revisions = sa.text("UPDATE memory_item_revisions SET observed_at = :moment WHERE item_id IN :ids").bindparams(
        sa.bindparam("ids", expanding=True)
    )
    with get_engine().begin() as conn:
        params = {"moment": moment, "ids": sorted(ids)}
        conn.execute(revisions, params)
        return int(conn.execute(items, params).rowcount or 0)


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
    from app.chat.session_memory import note_files, select_session_memory
    from src.memory_rules import USER_NOTES_PATH, render_personal_notes
    from src.repositories import memory_notes_repo

    session = next_conversation(user)
    selection = select_session_memory(session, {"id": user.user_id, "email": user.email})
    if selection.personal is None:
        raise NotebookNotDelivered(
            f"{user.email}'s notebook does not reach a new conversation: check the chat_user_memory switch, "
            "agent profiles, the memory setting and Postgres app state on the bench instance"
        )
    rendered = note_files(selection).get(USER_NOTES_PATH)
    if rendered is None:
        raise NotebookNotDelivered(f"{user.email}'s agnes_memory.md was not rendered (memory off or a render error)")
    active = memory_notes_repo().list_active(reader=_notebook_reader(user.agent_id))
    delivered = selection.personal
    delivered_ids = {note["id"] for note in delivered}
    return Notebook(
        text=rendered,
        all_notes_text=render_personal_notes(active, recipe=selection.recipe),
        active_notes=len(active),
        delivered_notes=len(delivered),
        shadowed_notes=sum(1 for note in active if note["id"] not in delivered_ids),
        delivered_chars=sum(len(str(note.get("content") or "")) for note in delivered),
    )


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
