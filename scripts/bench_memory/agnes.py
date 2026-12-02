from __future__ import annotations

import json
import secrets
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

from scripts.bench_memory.env import bench_env
from scripts.eval.arms import ChatSurface

SIDE_WORKLOADS = frozenset({"auto_title"})
LEDGER_FLUSH_S = 35.0
READ_ATTEMPTS = 3
READ_RETRY_WAIT_S = 10.0
TOKEN_KINDS = ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens", "cost_usd")
JOB_TERMINAL = ("done", "failed", "dead", "cancelled")
CAPTURE_SECTIONS: dict[str, dict[str, Any]] = {
    "features": {"personal_memory_capture": True},
    "session_analysis": {"enabled": True, "corpora": ["chat"]},
    "corporate_memory_v2": {"enabled": True, "check_daily_budget_usd": 0},
}
CAPTURE_ROUNDS = 40
_capture_lock = threading.Lock()


class CaptureFailed(RuntimeError):
    pass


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


def _worth_reading_again(exc: httpx.HTTPError) -> bool:
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


class Admin:
    def __init__(self, base_url: str, token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request(
        self, method: str, path: str, *, token: str | None = None, timeout: float = 60.0, **kwargs: Any
    ) -> httpx.Response:
        headers = {"Authorization": f"Bearer {token or self.token}"}
        attempts = READ_ATTEMPTS if method == "GET" else 1
        for attempt in range(1, attempts + 1):
            try:
                response = httpx.request(method, f"{self.base_url}{path}", headers=headers, timeout=timeout, **kwargs)
                response.raise_for_status()
                return response
            except httpx.HTTPError as exc:
                if attempt == attempts or not _worth_reading_again(exc):
                    raise
                print(f"read {path} failed ({exc!r}), attempt {attempt} of {attempts}", file=sys.stderr, flush=True)
                time.sleep(READ_RETRY_WAIT_S)
        raise AssertionError("unreachable")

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
        jwt = self.sign_in(user_id, email)
        pat = self.request("POST", "/auth/tokens", token=jwt, json={"name": "memory-bench"}).json()["token"]
        return user_id, pat

    def sign_in(self, user_id: str, email: str) -> str:
        password = secrets.token_hex(16)
        reset_url = self.request("POST", f"/api/users/{user_id}/reset-password").json()["reset_url"]
        token = parse_qs(urlparse(reset_url).query)["token"][0]
        form = {"email": email, "token": token, "password": password, "confirm_password": password}
        csrf = secrets.token_urlsafe(32)
        httpx.post(
            f"{self.base_url}/auth/password/reset/confirm",
            data=form,
            headers={"Cookie": f"web_csrf={csrf}", "X-CSRF-Token": csrf},
            timeout=60.0,
            follow_redirects=False,
        )
        login = self.request("POST", "/auth/password/login", json={"email": email, "password": password}).json()
        return str(login["access_token"])

    def configure(self, sections: dict[str, dict[str, Any]]) -> None:
        self.request("POST", "/api/admin/server-config", json={"sections": sections})

    def job_cost(self, job_id: str) -> float:
        total = 0.0
        params: dict[str, Any] = {"job_id": job_id, "limit": 1000}
        while True:
            body = self.request("GET", "/api/admin/telemetry/llm-calls", params=params).json()
            total += sum(float(row.get("cost_usd") or 0) for row in body["rows"])
            if len(body["rows"]) < params["limit"]:
                return total
            params |= {"before": body["next_before"], "before_id": body["next_before_id"]}

    def run_job(self, kind: str, *, timeout_s: float) -> dict:
        job = self.request("POST", "/api/jobs", json={"kind": kind, "payload": {}}).json()["job"]
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            job = self.request("GET", f"/api/jobs/{job['id']}").json()["job"]
            if job["status"] in JOB_TERMINAL:
                return dict(job)
            time.sleep(3)
        raise CaptureFailed(f"job {kind} {job['id']} still {job['status']} after {timeout_s:.0f}s")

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


def _unmetered(send: Callable[[], None]) -> None:
    send()


class WebChat:
    def __init__(self, base_url: str, session_token: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.session_token = session_token

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        response = httpx.request(
            method,
            f"{self.base_url}{path}",
            headers={"Authorization": f"Bearer {self.session_token}"},
            timeout=60.0,
            **kwargs,
        )
        response.raise_for_status()
        return response

    def open(self) -> tuple[str, str]:
        body = self._request("POST", "/api/chat/sessions", json={"surface": "web"}).json()
        parsed = urlparse(self.base_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return str(body["id"]), f"{scheme}://{parsed.netloc}{body['ws_url']}"

    def conversation(
        self, messages: list[str], *, timeout_s: float, metered: Callable[[Callable[[], None]], None] = _unmetered
    ) -> dict[str, Any]:
        from websockets.sync.client import connect

        session_id, ws_url = self.open()
        started = time.monotonic()
        try:
            with connect(ws_url, max_size=None, open_timeout=60, ping_interval=None) as socket:
                for text in messages:
                    metered(partial(_turn, socket, text, timeout_s=timeout_s))
        except BaseException:
            self.archive_quietly(session_id)
            raise
        return {"session_id": session_id, "seconds": round(time.monotonic() - started, 1), "turns": len(messages)}

    def ask(self, text: str, *, timeout_s: float) -> dict[str, Any]:
        from src.tool_call_capture import extract_tool_calls

        result = self.conversation([text], timeout_s=timeout_s)
        try:
            messages = self.messages(result["session_id"])
        finally:
            self.archive_quietly(result["session_id"])
        replies = [m for m in messages if m.get("role") == "assistant"]
        return result | {
            "answer": str((replies[-1].get("content") if replies else "") or ""),
            "tools": [call.name for call in extract_tool_calls(messages)],
        }

    def messages(self, session_id: str) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": 500}
        out: list[dict[str, Any]] = []
        while True:
            body = self._request("GET", f"/api/chat/sessions/{session_id}/messages", params=params).json()
            out += body["messages"]
            if not body.get("next_cursor"):
                return out
            params = {"limit": 500, "cursor": body["next_cursor"]}

    def archive(self, session_id: str) -> None:
        self._request("DELETE", f"/api/chat/sessions/{session_id}")

    def archive_quietly(self, session_id: str) -> None:
        try:
            self.archive(session_id)
        except httpx.HTTPError:
            pass

    def archive_history(self) -> int:
        live: list[str] = []
        params: dict[str, Any] = {"limit": 100}
        while True:
            body = self._request("GET", "/api/chat/sessions", params=params).json()
            live += [str(session["id"]) for session in body["sessions"]]
            if not body.get("next_cursor"):
                break
            params = {"limit": 100, "cursor": body["next_cursor"]}
        for session_id in live:
            self.archive(session_id)
        return len(live)


def _turn(socket: Any, text: str, *, timeout_s: float) -> None:
    client_msg_id = str(uuid.uuid4())
    socket.send(json.dumps({"type": "user_msg", "text": text, "client_msg_id": client_msg_id}))
    deadline = time.monotonic() + timeout_s
    error: str | None = None
    acknowledged = False
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"web chat turn did not finish within {timeout_s:.0f}s")
        frame = json.loads(socket.recv(timeout=remaining))
        kind = frame.get("type")
        if kind == "user_message_nack" and frame.get("client_msg_id") == client_msg_id:
            raise RuntimeError(f"web chat did not keep the turn: {frame.get('reason')} ({error or 'no message'})")
        if kind == "user_message_ack" and frame.get("client_msg_id") == client_msg_id:
            if frame.get("duplicate"):
                raise RuntimeError("web chat dropped the turn as a duplicate of an earlier one")
            acknowledged = True
        if kind == "error":
            error = f"{frame.get('kind')}: {frame.get('message')}"
            if frame.get("kind") in SENDER_REFUSALS:
                raise RuntimeError(f"web chat refused the turn: {error}")
        if kind == "done" and acknowledged:
            if error:
                raise RuntimeError(f"web chat turn failed: {error}")
            return


SENDER_REFUSALS = frozenset({"daily_budget", "max_session_tokens", "rate_limit", "message_too_long"})


def require_capture(user: BenchUser) -> None:
    from app.chat.user_memory import personal_mode
    from app.instance_config import get_memory_config, get_session_analysis_config
    from src.corporate_memory.personal_capture import personal_capture_on

    analysis = get_session_analysis_config()
    refusals = [
        reason
        for reason, refused in (
            ("the personal_memory_capture switch or chat user memory is off", not personal_capture_on()),
            ("corporate memory is off", get_memory_config() is None),
            ("session analysis does not read the chat corpus", analysis is None or "chat" not in analysis["corpora"]),
            (f"{user.email}'s memory setting is not Auto", personal_mode(user.user_id) != "auto"),
        )
        if refused
    ]
    if refusals:
        raise CaptureFailed("automatic capture would not run on the bench instance: " + "; ".join(refusals))


def unrouted_signals(user: BenchUser) -> list[dict]:
    from src.corporate_memory.personal_capture import PERSONAL_LOOKBACK_DAYS
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_signals_repo

    return list(
        memory_signals_repo().unconsumed_personal_signals(
            owner_user_id=user.user_id,
            since=datetime.now(UTC) - timedelta(days=PERSONAL_LOOKBACK_DAYS),
            reader=MemoryReader.personal_router(user.user_id),
        )
    )


def retire_unrouted_signals(user: BenchUser) -> int:
    from src.repositories import memory_signals_repo

    pending = unrouted_signals(user)
    for row in pending:
        memory_signals_repo().mark_personal_routed(row["id"], note_id=None)
    return len(pending)


def captured(thread_ids: list[str]) -> dict[str, bool]:
    from scripts.bench_memory.cbb_agnes import capture_status
    from src.repositories import session_facets_repo
    from src.repositories.memory_signals_pg import CAPTURE_COMPLETE
    from src.session_analysis.record import facets_prompt_version

    wanted = facets_prompt_version(knowledge_signals=True, personal_signals=True)
    facets = session_facets_repo().get_cache_keys("chat", thread_ids)
    return {
        thread: int((facets.get(thread) or (None, 0))[1] or 0) >= wanted
        and capture_status(thread, source="chat") == CAPTURE_COMPLETE
        for thread in thread_ids
    }


def drain_capture(
    admin: Admin, user: BenchUser, thread_ids: list[str], *, settled_at: float, job_timeout_s: float
) -> dict[str, Any]:
    from src.conversation_export import SETTLE_WINDOW

    wait = settled_at + SETTLE_WINDOW.total_seconds() + 5 - time.time()
    if wait > 0:
        time.sleep(wait)
    job_ids: list[str] = []
    with _capture_lock:
        for _ in range(CAPTURE_ROUNDS):
            if all(captured(thread_ids).values()):
                break
            job = admin.run_job("session-facets", timeout_s=job_timeout_s)
            job_ids.append(str(job["id"]))
            if job["status"] != "done":
                raise CaptureFailed(f"session-facets job {job['id']} ended {job['status']}: {job.get('error')}")
        else:
            missing = sorted(t for t, done in captured(thread_ids).items() if not done)
            raise CaptureFailed(f"capture never completed for {len(missing)} conversations: {missing}")
    unrouted = unrouted_signals(user)
    if unrouted:
        raise CaptureFailed(f"personal routing left {len(unrouted)} captured signals without a note or a decision")
    return {
        "mode": "jobs",
        "jobs": len(job_ids),
        "cost_usd": round(sum(admin.job_cost(job_id) for job_id in job_ids), 6),
    }


def backdate_conversation(session_id: str, moment: datetime) -> int:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    first_message = sa.text("SELECT min(created_at) FROM chat_messages WHERE session_id = :id")
    messages = sa.text("UPDATE chat_messages SET created_at = created_at + :shift WHERE session_id = :id")
    session = sa.text(
        "UPDATE chat_sessions SET started_at = started_at + :shift, last_message_at = last_message_at + :shift, "
        "private_since = private_since + :shift WHERE id = :id"
    )
    with get_engine().begin() as conn:
        first = conn.execute(first_message, {"id": session_id}).scalar()
        if first is None:
            return 0
        params = {"id": session_id, "shift": moment - first}
        moved = int(conn.execute(messages, params).rowcount or 0)
        conn.execute(session, params)
        return moved


def capture_in_process(user: BenchUser, thread_ids: list[str]) -> dict[str, Any]:
    from app.instance_config import get_session_analysis_config
    from app.worker.kinds_session_facets import _chat_records, record_from_conversation, session_analysis_extractor
    from scripts.bench_memory.refusal import raise_if_refused
    from src.corporate_memory.capture import CaptureStatus, capture_memory_signals
    from src.corporate_memory.llm_client import build_memory_extractor
    from src.observability.llm_context import llm_context
    from src.repositories import session_facets_repo
    from src.session_analysis.extract import FacetExtractionError, extract_facets
    from src.session_analysis.llm_model import extractor_model

    cfg = get_session_analysis_config()
    if cfg is None:
        raise CaptureFailed("session analysis is off")
    extractor = session_analysis_extractor(cfg["model"], "session_facets")
    memory_extractor = build_memory_extractor()
    model = extractor_model(extractor) or cfg["model"] or "unknown"
    label = f"bench-capture-{uuid.uuid4().hex}"
    with _capture_lock, llm_context(job_id=label):
        for thread_id in thread_ids:
            rows = _chat_records([thread_id])
            if not rows:
                raise CaptureFailed(f"conversation {thread_id} cannot be read back for capture")
            record = record_from_conversation(rows[0])
            try:
                facets = extract_facets(record, extractor, model=model, knowledge_signals=True, personal_signals=True)
            except FacetExtractionError as exc:
                for cause in (exc, exc.__cause__):
                    if cause is not None:
                        raise_if_refused(cause)
                raise CaptureFailed(f"facet extraction failed for {thread_id}: {exc}") from exc
            session_facets_repo().upsert(facets.to_row())
            status = capture_memory_signals(
                facets,
                memory_extractor,
                model=extractor_model(memory_extractor) or model,
                arrived_at=datetime.now(UTC),
            )
            if status is not CaptureStatus.STORED:
                raise CaptureFailed(f"capture of {thread_id} ended {status}")
    missing = sorted(t for t, done in captured(thread_ids).items() if not done)
    if missing:
        raise CaptureFailed(f"capture never completed for {len(missing)} conversations: {missing}")
    unrouted = unrouted_signals(user)
    if unrouted:
        raise CaptureFailed(f"personal routing left {len(unrouted)} captured signals without a note or a decision")
    return {"mode": "inprocess", "jobs": 0, "capture_label": label}


def notes_with_ids(user: BenchUser, ids: set[str]) -> list[dict]:
    from src.repositories import memory_notes_repo

    return [note for note in memory_notes_repo().list(reader=_notebook_reader(user.agent_id)) if str(note["id"]) in ids]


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


def erase_notes(user: BenchUser, ids: set[str]) -> None:
    from src.repositories import memory_notes_repo

    reader = _notebook_reader(user.agent_id)
    notes = memory_notes_repo()
    for note_id in sorted(ids):
        notes.erase(note_id, reader=reader)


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
            f"{user.email}'s notebook does not reach a new conversation: check agent profiles, "
            "the memory setting and Postgres app state on the bench instance"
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


SANDBOX_NETWORK = f"{bench_env('BENCH_PREFIX', 'agnes-bench')}-kaisbx"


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
