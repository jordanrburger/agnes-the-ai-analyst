"""A conversation refused by the per-user cap has to say so ON SCREEN.

The server has always refused well: `create_session` raises
`ConcurrencyCapHit`, `POST /api/chat/sessions` turns it into a structured 429.
What was missing is the last hop. The landing's send path caught every failure
with one sentence — "Agnes couldn't be reached just now" — which is an OUTAGE,
and a cap is not one: nothing is down, the reader is holding every slot they
have, and the fix is theirs to make in about two seconds. So a refusal the
server took care to explain arrived as a claim that the product was
unreachable, with the real reason reaching the browser console and nowhere
else. Three times in one acceptance run on 1.0.0, several minutes each
(#2593).

Two halves, and they have to meet:

* the refusal carries the NUMBERS and the ids it counted — `hint` is a log
  line with somebody's address in it ("user <email> has 3 active sessions;
  cap = 3") and cannot be shown to anyone;
* the client maps that onto the shared copy in `chat_errors.js` — named cause,
  caution tone (a cap the reader can clear is not a fault), and the titles of
  the conversations holding the slots, because "wait for one, or delete it"
  is only actionable if you know which.

The client half runs the shipped functions under node, in the style of
`tests/test_chat_starter_click.py`: grepping for `refusalCopy` would pass with
the call sitting behind an `if (false)`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.chat.persistence import ChatRepository
from app.chat.types import SessionState, Surface
from tests._system_db import migrated_system_db

CHAT_JS = Path("app/web/static/js/chat.js")
CHAT_ERRORS_JS = Path("app/web/static/js/chat_errors.js")

TEST_USER = {"id": "capuser1", "email": "capuser1@test.com", "is_admin": False}


# ---------------------------------------------------------------------------
# The exception carries what the refusal has to say
# ---------------------------------------------------------------------------


@pytest.fixture
def manager(tmp_path):
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.workdir import WorkdirManager

    conn = migrated_system_db()
    repo = ChatRepository(conn)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value=str(tmp_path))
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def _hold(mgr, chat_id: str, user_email: str) -> None:
    """Make `chat_id` count against the cap, the way an attach does."""
    from app.chat.manager import LiveSession

    mgr._live[chat_id] = LiveSession(
        chat_id=chat_id,
        user_email=user_email,
        state=SessionState.ACTIVE,
        handle=None,
        started_at=datetime.now(UTC),
        last_activity=datetime.now(UTC),
    )


def test_the_cap_refusal_carries_the_numbers_and_the_ids_it_counted(manager) -> None:
    import asyncio

    from app.chat.manager import ConcurrencyCapHit

    async def _run():
        held = []
        for _ in range(2):
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB)
            _hold(manager, s.id, "u@x")
            held.append(s.id)
        with pytest.raises(ConcurrencyCapHit) as caught:
            await manager.create_session(user_email="u@x", surface=Surface.WEB)
        return held, caught.value

    held, exc = asyncio.run(_run())

    assert exc.active == 2
    assert exc.cap == 2
    # The ids the cap counted — what a client needs to NAME the conversations
    # holding the slots rather than sending the reader to find them.
    assert set(exc.session_ids) == set(held)
    # Sorted, so two identical refusals name the same conversations in the same
    # order; a set's iteration order is not, and a list that reshuffles between
    # two refusals reads as two different facts.
    assert list(exc.session_ids) == sorted(held)
    # `str(exc)` is unchanged — it is what the logs and `hint` have always
    # carried, and the structured fields are additions beside it, not a
    # replacement anyone has to re-parse.
    assert str(exc) == "user u@x has 2 active sessions; cap = 2"


def test_a_tools_run_and_a_chat_count_against_one_cap_under_one_lock(manager) -> None:
    import asyncio
    import threading

    from app.chat import tool_runtime
    from app.chat.manager import ConcurrencyCapHit, set_current_chat_manager

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()

    def on_loop(coro):
        return asyncio.run_coroutine_threadsafe(coro, loop).result()

    async def install() -> None:
        set_current_chat_manager(manager)

    on_loop(install())
    try:
        chat = on_loop(manager.create_session(user_email="u@x", surface=Surface.WEB))
        _hold(manager, chat.id, "u@x")
        release = tool_runtime.take_slot("u@x", "tools-run", manager.config)
        with pytest.raises(ConcurrencyCapHit) as refused:
            on_loop(manager.create_session(user_email="u@x", surface=Surface.WEB))
        release()
        second = on_loop(manager.create_session(user_email="u@x", surface=Surface.WEB))
        locked = threading.Event()

        async def fill_the_cap_once_the_run_waits() -> None:
            async with manager.cap_lock("u@x"):
                before = asyncio.all_tasks()
                locked.set()
                deadline = loop.time() + 5
                while not asyncio.all_tasks() - before and loop.time() < deadline:
                    await asyncio.sleep(0)
                _hold(manager, second.id, "u@x")

        holder = asyncio.run_coroutine_threadsafe(fill_the_cap_once_the_run_waits(), loop)
        locked.wait(5)
        with pytest.raises(ConcurrencyCapHit) as waited:
            tool_runtime.take_slot("u@x", "tools-run", manager.config)
        holder.result()
    finally:
        set_current_chat_manager(None)
        loop.call_soon_threadsafe(loop.stop)

    assert set(refused.value.session_ids) == {chat.id, "tools-run"}
    assert set(waited.value.session_ids) == {chat.id, second.id}


def test_the_producer_side_refusal_carries_the_numbers_without_ids(tmp_path) -> None:
    """The Slack-surface twin counts leases without enumerating them, so it has
    the two numbers and no ids. It must still carry the numbers: an empty id
    list is "nothing to name here", not "no cap was hit"."""
    from app.chat.config import ChatConfig
    from app.chat.manager import ConcurrencyCapHit, resolve_or_create_slack_session

    conn = migrated_system_db()
    repo = ChatRepository(conn)

    import app.chat.manager as manager_mod

    original = manager_mod.count_foreign_lease_sessions
    manager_mod.count_foreign_lease_sessions = lambda _repo, _email: 5
    try:
        with pytest.raises(ConcurrencyCapHit) as caught:
            resolve_or_create_slack_session(
                repo,
                ChatConfig(enabled=True, concurrency_per_user=3),
                user_email="u@x",
                surface=Surface.SLACK_DM,
                slack_channel_id="C1",
            )
    finally:
        manager_mod.count_foreign_lease_sessions = original

    assert caught.value.active == 5
    assert caught.value.cap == 3
    assert caught.value.session_ids == ()


# ---------------------------------------------------------------------------
# The endpoint hands all of it to the browser
# ---------------------------------------------------------------------------


@pytest.fixture
def cap_env(tmp_path, monkeypatch):
    """Chat router on a real ChatManager whose cap is 2, with both slots held."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)

    from app.api.chat import require_chat_access
    from app.api.chat import router as chat_router
    from app.auth.dependencies import get_current_user
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.workdir import WorkdirManager
    from src.db import get_system_db

    repo = ChatRepository(get_system_db())
    provider = MagicMock()
    provider.spawn = AsyncMock()
    workdir_mgr = MagicMock(spec=WorkdirManager)
    workdir_mgr.ensure_user_workdir = MagicMock()
    workdir_mgr.prepare_session_dir = MagicMock(return_value=str(tmp_path))
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )

    app = FastAPI()
    app.include_router(chat_router)
    app.state.chat_manager = mgr
    app.state.chat_repo = repo

    async def _granted_user(user: dict = Depends(get_current_user)) -> dict:
        return user

    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    app.dependency_overrides[require_chat_access] = _granted_user
    return TestClient(app), mgr


def test_the_endpoint_answers_429_with_everything_the_screen_needs(cap_env) -> None:
    client, mgr = cap_env

    held = []
    for _ in range(2):
        created = client.post("/api/chat/sessions", json={})
        assert created.status_code == 201
        chat_id = created.json()["id"]
        _hold(mgr, chat_id, TEST_USER["email"])
        held.append(chat_id)

    refused = client.post("/api/chat/sessions", json={})
    assert refused.status_code == 429
    detail = refused.json()["detail"]

    # Unchanged: the machine-readable name every surface already switches on,
    # and the log line.
    assert detail["kind"] == "concurrency_cap"
    assert detail["hint"] == f"user {TEST_USER['email']} has 2 active sessions; cap = 2"
    # New, and the whole point: the two numbers the screen has to say, and the
    # conversations it can name.
    assert detail["open"] == 2
    assert detail["cap"] == 2
    assert sorted(detail["sessions"]) == sorted(held)


def test_the_hint_is_never_the_only_thing_a_client_could_show(cap_env) -> None:
    """`hint` carries the caller's own address. A client that showed it would
    be pasting an email into the page to explain a cap — which is why the
    numbers ride separately, and why this asserts the two are not the same
    field wearing a different name."""
    client, mgr = cap_env
    for _ in range(2):
        created = client.post("/api/chat/sessions", json={})
        _hold(mgr, created.json()["id"], TEST_USER["email"])

    detail = client.post("/api/chat/sessions", json={}).json()["detail"]
    assert TEST_USER["email"] in detail["hint"]
    assert TEST_USER["email"] not in json.dumps({k: v for k, v in detail.items() if k != "hint"})


# ---------------------------------------------------------------------------
# What the landing actually says — the shipped code, run
# ---------------------------------------------------------------------------


def _node() -> str:
    node = shutil.which("node")
    if not node:  # pragma: no cover - environment dependent
        pytest.skip("node is not available")
    return node


def _slice_fn(src: str, opener: str) -> str:
    start = src.index(opener)
    return src[start : src.index("\n}\n", start) + 3]


def _notice(err: dict, sessions_cache: list[dict] | None = None, brand: str | None = None) -> dict:
    """Run chat.js's `_submitFailureNotice` against its real dependencies.

    The helpers are sliced out (chat.js is not importable under node — it
    reaches for `document` at module scope) but `refusalCopy` and
    `requestErrorTone` are imported from the shipped `chat_errors.js`, so what
    this asserts on is the real mapping and the real sentences.

    The outage sentence names the instance's own brand via `_brandName()`,
    which reads `#chat-agent-select`'s `data-brand` off the live document —
    faked here as a single node, `brand=None` leaving it absent for the
    "Agnes" fallback (same seam as `TestWhoseNameIsInTheCopy` in
    `tests/test_chat_reach_line.py`).
    """
    src = CHAT_JS.read_text(encoding="utf-8")
    fake_wrap = "null" if brand is None else json.dumps({"dataset": {"brand": brand}})
    script = "\n".join(
        [
            f"import {{ refusalCopy, requestErrorTone }} from {json.dumps(CHAT_ERRORS_JS.resolve().as_uri())};",
            f"const _sessionsCache = {json.dumps(sessions_cache or [])};",
            f"const document = {{ getElementById: () => ({fake_wrap}) }};",
            _slice_fn(src, "function _brandName() {"),
            _slice_fn(src, "function _submitFailureNotice(err) {"),
            _slice_fn(src, "function _openConversationTitles(ids) {"),
            f"process.stdout.write(JSON.stringify(_submitFailureNotice({json.dumps(err)})));",
        ]
    )
    out = subprocess.run([_node(), "--input-type=module", "-e", script], capture_output=True, text=True, check=False)
    assert out.returncode == 0, f"node failed:\n{out.stderr}"
    return json.loads(out.stdout)


















# ---------------------------------------------------------------------------
# …and the catch actually uses it
# ---------------------------------------------------------------------------


def _submit_catch(js: str) -> str:
    """`submitUserMessage`'s catch block — from `} catch (err) {` to the
    `return;` that ends it."""
    start = js.index("async function submitUserMessage(")
    body = js[start : js.index("\n}\n", start)]
    return body[body.index("} catch (err) {") :]


