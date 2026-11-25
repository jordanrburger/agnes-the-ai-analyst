"""Tests for the chat session-workspace file endpoints (#1611).

TDD suite: written before the implementation. Covers:

  - GET  /api/chat/sessions/{chat_id}/files            (list)
  - GET  /api/chat/sessions/{chat_id}/files/download   (download one file)
  - POST /api/chat/sessions/{chat_id}/files/save-artefact

Ownership: every route 404s for an unknown session and for a session owned
by a different user (same non-leaking posture as GET .../messages).

Containment: the requested path resolves inside the caller's session dir or
their own workspace (the session dir symlinks ``.claude``/``snapshots``/…
into the workspace, and skills write deliverables through those links).
A symlink escaping both bases is a 404 — the agent controls filenames and
symlink targets inside the sandbox, so they are adversarial input.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TEST_USER = {"id": "user_files_tester", "email": "files@test.com", "is_admin": False}
OTHER_USER = {"id": "user_other", "email": "other@test.com", "is_admin": False}

CHAT_ID = "chat_filestest01"


class _FakeChatRepo:
    """get_session-only stand-in for app.state.chat_repo."""

    def __init__(self, sessions: dict[str, str], sandbox_ids: dict[str, str | None] | None = None):
        # chat_id -> owner email
        self._sessions = sessions
        # chat_id -> sandbox_id override. Chats not listed here default to
        self._sandbox_ids = sandbox_ids or {}

    def get_session(self, chat_id: str):
        email = self._sessions.get(chat_id)
        if email is None:
            return None
        sandbox_id = self._sandbox_ids.get(chat_id, f"sandbox-placeholder:{chat_id}")
        return SimpleNamespace(id=chat_id, user_email=email, sandbox_id=sandbox_id)


#: The host-path harness default. Explicit on purpose: the instance default
#: provider is ``kai-agent``, and _chat_config_for_delivery's fallback would
#: load exactly that — flipping every host-walk test onto the engine branch.
_DOCKER_CONFIG = SimpleNamespace(provider="docker")


def _make_app(
    *,
    data_dir: Path,
    sessions: dict[str, str] | None = None,
    sandbox_ids: dict[str, str | None] | None = None,
    chat_config: object | None = _DOCKER_CONFIG,
) -> FastAPI:

    from app.api.chat_session_files import require_chat_access
    from app.api.chat_session_files import router as files_router

    app = FastAPI()
    app.include_router(files_router)
    app.state.chat_repo = _FakeChatRepo(
        sessions if sessions is not None else {CHAT_ID: TEST_USER["email"]}, sandbox_ids
    )
    if chat_config is not None:
        app.state.chat_config = chat_config
    app.dependency_overrides[require_chat_access] = lambda: TEST_USER
    return app


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _isolate_module_level_engine_state():
    """`_ENGINE_LISTING_FAILURE_LOGGED` is process-scoped by design — which
    chat has already logged a traceback outlives a single request. That makes
    it leak between tests: one case exercising a failing listing would
    otherwise decide what a later, unrelated case sees. Cleared per test so
    each states its own premise.

    (There used to be a second memo here — an engine capability cache keyed
    by base URL — removed because it could be poisoned by one chat's
    session-specific failure and then mislead every other chat on the same
    engine; see the block comment above `_ENGINE_LISTING_FAILURE_LOGGED` in
    `chat_session_files.py`.)
    """
    from app.api import chat_session_files as mod

    mod._ENGINE_LISTING_FAILURE_LOGGED.clear()
    yield
    mod._ENGINE_LISTING_FAILURE_LOGGED.clear()


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("DATA_DIR", str(d))
    return d


@pytest.fixture
def session_dir(data_dir: Path) -> Path:
    """A session dir shaped like WorkdirManager.prepare_session_dir builds it:
    real files in the session dir + a ``.claude`` symlink into the workspace."""
    from app.chat.workdir import _safe_email_dir

    slug = _safe_email_dir(TEST_USER["email"])
    ws = data_dir / "users" / slug / "workspace"
    (ws / ".claude" / "skills" / "sales-proposal").mkdir(parents=True)
    sdir = data_dir / "users" / slug / "sessions" / CHAT_ID
    sdir.mkdir(parents=True)
    (sdir / ".claude").symlink_to(ws / ".claude")
    return sdir


@pytest.fixture
def client(data_dir: Path, session_dir: Path) -> TestClient:
    return TestClient(_make_app(data_dir=data_dir))


# ---------------------------------------------------------------------------
# Ownership / auth
# ---------------------------------------------------------------------------


def test_unknown_session_404(client: TestClient) -> None:
    assert client.get("/api/chat/sessions/chat_nope/files").status_code == 404


def test_foreign_session_404(data_dir: Path, session_dir: Path) -> None:
    app = _make_app(data_dir=data_dir, sessions={CHAT_ID: OTHER_USER["email"]})
    client = TestClient(app)
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files").status_code == 404
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "x.txt"}).status_code == 404
    assert client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "x.txt"}).status_code == 404


def test_unauthenticated_rejected(data_dir: Path, session_dir: Path) -> None:
    from app.api.chat_session_files import router as files_router

    app = FastAPI()
    app.include_router(files_router)
    app.state.chat_repo = _FakeChatRepo({CHAT_ID: TEST_USER["email"]})
    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code in (401, 403)


def test_restricted_principal_403(data_dir: Path, session_dir: Path) -> None:
    from app.api.chat_session_files import require_chat_access
    from app.api.chat_session_files import router as files_router
    from app.auth.session_principal import AgentPrincipal

    app = FastAPI()
    app.include_router(files_router)
    app.state.chat_repo = _FakeChatRepo({CHAT_ID: TEST_USER["email"]})
    principal = AgentPrincipal(session_id=CHAT_ID, agent_id="agent-restricted", owner_user_id=str(TEST_USER["id"]), owner_email=str(TEST_USER["email"]), intersection={})
    app.dependency_overrides[require_chat_access] = lambda: principal
    client = TestClient(app)
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files").status_code == 403


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def test_list_files_in_session_dir(client: TestClient, session_dir: Path) -> None:
    url = f"/api/chat/sessions/{CHAT_ID}/files"
    (session_dir / "runner.py").write_text("# staged sandbox runner\n", encoding="utf-8")

    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    assert resp.json()["source"] == "host"
    assert resp.json()["files"] == []

    output = session_dir / "outputs" / "runner.py"
    output.parent.mkdir()
    output.write_bytes(b"print('user output')\n")
    (session_dir / "chart.svg").write_bytes(b"<svg/>")

    resp = client.get(url)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    paths = {f["path"] for f in body["files"]}
    assert paths == {"outputs/runner.py", "chart.svg"}
    row = next(f for f in body["files"] if f["path"] == "outputs/runner.py")
    assert row["name"] == "runner.py"
    assert row["size_bytes"] == output.stat().st_size
    assert row["modified_at"]


def test_list_excludes_the_workspace_template(client: TestClient, session_dir: Path) -> None:
    """The template trees symlinked into EVERY session dir are not session
    output. Listing them buried the real deliverable under the operator's
    bundled skills and scaffolds — observed live, dozens of
    `scaffolds/nodejs-dashboard/...` rows above the file the user asked for.

    (This reverses the original #1611 reading, which followed `.claude/`
    because the reported skill wrote there. The engine's own sandbox browser
    filters dot-directories anyway, so such a file was never reachable on that
    surface; the workspace prompt now directs deliverables to `outputs/`.)"""
    ws = session_dir.resolve().parent.parent / "workspace"
    (ws / ".claude" / "skills" / "sales-proposal").mkdir(parents=True, exist_ok=True)
    (ws / ".claude" / "skills" / "sales-proposal" / "SKILL.md").write_bytes(b"template")
    (ws / "scaffolds" / "nodejs-dashboard" / "src").mkdir(parents=True, exist_ok=True)
    (ws / "scaffolds" / "nodejs-dashboard" / "src" / "App.tsx").write_bytes(b"template")
    (ws / "CLAUDE.md").write_bytes(b"template")
    for entry in (".claude", "scaffolds", "CLAUDE.md"):
        link = session_dir / entry
        if not link.exists():
            link.symlink_to(ws / entry)

    (session_dir / "outputs").mkdir(exist_ok=True)
    (session_dir / "outputs" / "report.docx").write_bytes(b"real deliverable")

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    paths = {f["path"] for f in resp.json()["files"]}
    assert "outputs/report.docx" in paths
    assert not any(p.startswith((".claude/", "scaffolds/")) or p == "CLAUDE.md" for p in paths), (
        f"workspace-template entries leaked into the listing: {sorted(paths)}"
    )


def _visible_uploads(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    import app.api.chat_session_files as mod
    from app.chat.workdir import user_uploads_dir

    monkeypatch.setattr(
        mod, "visible_upload_paths", lambda email, chat_id: {name: user_uploads_dir(email) / name for name in names}
    )


def _pooled_uploads(session_dir: Path, **files: bytes) -> Path:
    pool = session_dir.resolve().parent.parent / "workspace" / "uploads"
    pool.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (pool / name).write_bytes(data)
    return pool


def _listed(client: TestClient) -> set[str]:
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200, resp.text
    return {f["path"] for f in resp.json()["files"]}


def test_list_shows_this_chats_uploads_from_the_pool(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pooled_uploads(session_dir, **{"deck.pptx": b"uploaded bytes", "other.csv": b"a,b"})
    _visible_uploads(monkeypatch, "deck.pptx")

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    row = next(f for f in resp.json()["files"] if f["path"] == "uploads/deck.pptx")
    assert row["name"] == "deck.pptx"
    assert row["size_bytes"] == len(b"uploaded bytes")
    assert "uploads/other.csv" not in _listed(client)


def test_list_shows_the_newest_upload_first(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = _pooled_uploads(session_dir, **{"a-new.pdf": b"today", "z-old.pdf": b"last month"})
    os.utime(pool / "z-old.pdf", (1_000_000_000, 1_000_000_000))
    _visible_uploads(monkeypatch, "a-new.pdf", "z-old.pdf")

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    uploads = [f["path"] for f in resp.json()["files"] if f["path"].startswith("uploads/")]
    assert uploads == ["uploads/a-new.pdf", "uploads/z-old.pdf"]


def test_list_cap_keeps_the_newest_uploads(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.api.chat_session_files as mod

    pool = _pooled_uploads(session_dir, **{"a-new.pdf": b"today", "z-old.pdf": b"last month"})
    os.utime(pool / "z-old.pdf", (1_000_000_000, 1_000_000_000))
    _visible_uploads(monkeypatch, "a-new.pdf", "z-old.pdf")
    monkeypatch.setattr(mod, "_MAX_LIST_FILES", 1)

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    assert [f["path"] for f in resp.json()["files"]] == ["uploads/a-new.pdf"]
    assert resp.json()["truncated"] is True


def test_list_shows_an_upload_the_session_dir_never_received(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pooled_uploads(session_dir, **{"late.pdf": b"uploaded mid-session"})
    _visible_uploads(monkeypatch, "late.pdf")

    assert not (session_dir / "uploads").exists()
    assert "uploads/late.pdf" in _listed(client)


def test_list_never_walks_the_session_uploads_dir(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (session_dir / "uploads").mkdir()
    (session_dir / "uploads" / "stale.pptx").write_bytes(b"linked copy")
    _visible_uploads(monkeypatch, "stale.pptx")

    assert not any(p.startswith("uploads/") for p in _listed(client))


def test_list_hides_files_in_an_outputs_subfolder(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs" / "report").mkdir(parents=True)
    (session_dir / "outputs" / "report" / "chart.png").write_bytes(b"png")
    (session_dir / "outputs" / "summary.docx").write_bytes(b"docx")

    listed = _listed(client)

    assert "outputs/summary.docx" in listed
    assert not any(p.startswith("outputs/report/") for p in listed)


def test_output_subfolder_predicate() -> None:
    from app.api.chat_session_files import _in_output_subfolder

    assert _in_output_subfolder("outputs/report/chart.png")
    assert not _in_output_subfolder("outputs/summary.docx")
    assert not _in_output_subfolder("notes/report/chart.png")


def test_list_skips_symlink_planted_in_the_pool(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = tmp_path / "secret.pdf"
    secret.write_bytes(b"not an upload")
    pool = _pooled_uploads(session_dir)
    (pool / "deck.pptx").symlink_to(secret)
    _visible_uploads(monkeypatch, "deck.pptx")

    assert "uploads/deck.pptx" not in _listed(client)


def test_list_skips_uploads_when_nothing_is_visible(client: TestClient, session_dir: Path, monkeypatch) -> None:
    _visible_uploads(monkeypatch)
    _pooled_uploads(session_dir, **{"deck.pptx": b"uploaded bytes"})

    assert not any(p.startswith("uploads/") for p in _listed(client))


def test_download_serves_the_current_pool_bytes(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (session_dir / "uploads").mkdir()
    (session_dir / "uploads" / "notes.txt").write_bytes(b"old bytes")
    _pooled_uploads(session_dir, **{"notes.txt": b"replaced bytes"})
    _visible_uploads(monkeypatch, "notes.txt")

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "uploads/notes.txt"})
    assert resp.status_code == 200
    assert resp.content == b"replaced bytes"
    assert "attachment" in resp.headers["content-disposition"]


def test_preview_and_raw_serve_the_pool_bytes(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pooled_uploads(session_dir, **{"notes.txt": b"hello from the pool"})
    _visible_uploads(monkeypatch, "notes.txt")

    preview = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "uploads/notes.txt"})
    assert preview.status_code == 200
    assert preview.json()["text"] == "hello from the pool"

    _pooled_uploads(session_dir, **{"chart.png": b"\x89PNG pool bytes"})
    _visible_uploads(monkeypatch, "notes.txt", "chart.png")
    raw = client.get(f"/api/chat/sessions/{CHAT_ID}/files/raw", params={"path": "uploads/chart.png"})
    assert raw.status_code == 200
    assert raw.content == b"\x89PNG pool bytes"


def test_invisible_upload_is_not_served(client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pooled_uploads(session_dir, **{"other.png": b"another chat's upload", "other.txt": b"another chat's text"})
    _visible_uploads(monkeypatch, "deck.pptx")

    for route in ("download", "raw"):
        resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/{route}", params={"path": "uploads/other.png"})
        assert resp.status_code == 404, (route, resp.status_code)
    preview = client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "uploads/other.txt"})
    assert "another chat's text" not in preview.text


def test_engine_chat_without_a_sandbox_lists_its_uploads(
    data_dir: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pooled_uploads(session_dir, **{"deck.pptx": b"uploaded bytes"})
    _visible_uploads(monkeypatch, "deck.pptx")
    app = _make_app(
        data_dir=data_dir,
        sandbox_ids={CHAT_ID: None},
        chat_config=SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.invalid:3000"),
    )

    assert "uploads/deck.pptx" in _listed(TestClient(app))


def test_outputs_sort_ahead_of_other_session_files(client: TestClient, session_dir: Path) -> None:
    """`outputs/` is where the prompt tells the agent to leave deliverables, so
    it leads the list even when incidental scratch is newer."""
    (session_dir / "outputs").mkdir(exist_ok=True)
    deliverable = session_dir / "outputs" / "report.docx"
    scratch = session_dir / "scratch.txt"
    deliverable.write_bytes(b"deliverable")
    scratch.write_bytes(b"scratch")
    os.utime(deliverable, (1_000_000_000, 1_000_000_000))  # deliberately OLDER

    files = client.get(f"/api/chat/sessions/{CHAT_ID}/files").json()["files"]
    assert next(f["path"] for f in files) == "outputs/report.docx"


def test_list_sorted_by_mtime_desc(client: TestClient, session_dir: Path) -> None:
    old = session_dir / "old.txt"
    new = session_dir / "new.txt"
    old.write_bytes(b"old")
    new.write_bytes(b"new")
    os.utime(old, (1_000_000_000, 1_000_000_000))
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    files = resp.json()["files"]
    assert [f["name"] for f in files] == ["new.txt", "old.txt"]


def test_list_skips_noise_dirs_and_escaping_symlinks(client: TestClient, session_dir: Path, data_dir: Path) -> None:
    (session_dir / "__pycache__").mkdir()
    (session_dir / "__pycache__" / "junk.pyc").write_bytes(b"x")
    (session_dir / ".git").mkdir()
    (session_dir / ".git" / "HEAD").write_bytes(b"ref")

    # Symlink escaping both containment bases (points at DATA_DIR/state).
    secret_dir = data_dir / "state"
    secret_dir.mkdir()
    (secret_dir / "system.duckdb").write_bytes(b"top-secret")
    (session_dir / "loot").symlink_to(secret_dir)
    (session_dir / "loot.txt").symlink_to(secret_dir / "system.duckdb")

    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files")
    paths = {f["path"] for f in resp.json()["files"]}
    assert not any(p.startswith(("__pycache__", ".git")) for p in paths)
    assert not any(p.startswith("loot") for p in paths)


def test_list_empty_when_session_dir_missing(data_dir: Path) -> None:
    """A docker-provider session that never spawned lists empty (host path)."""
    app = _make_app(data_dir=data_dir)
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body["files"] == []
    assert body["source"] == "host"
    assert body["supported"] is True


# ---------------------------------------------------------------------------
# Provider gating (kai-agent = engine sandbox; host dir is template noise)
# ---------------------------------------------------------------------------

_KAI_CONFIG = SimpleNamespace(provider="kai-agent", kai_agent_url="http://engine.invalid:3000")


def _engine_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Point the engine transport at a 404-everything engine (an engine
    build without the sandbox-files routes / an unknown chat) and stub the
    JWT mint. The full proxy behavior matrix lives in
    tests/test_chat_kai_engine_files.py."""
    import httpx

    import app.api.chat_session_files as mod
    from app.api import kai

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(lambda request: httpx.Response(404)))
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))


def test_list_under_kai_agent_reports_unsupported_not_workspace_noise(
    data_dir: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under kai-agent the host session dir exists but holds only workspace
    template symlinks — listing it would surface hundreds of files that are
    not session output. When the engine has no files channel, the listing
    must be an honest ``supported: false``, never the template noise."""
    _engine_gone(monkeypatch)
    noise = session_dir.resolve() / ".claude" / "skills" / "sales-proposal" / "SKILL.md"
    noise.write_bytes(b"template noise")
    app = _make_app(data_dir=data_dir, chat_config=_KAI_CONFIG)
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body["files"] == []
    assert body["source"] == "engine"
    assert body["supported"] is False


def test_list_under_kai_agent_skips_the_engine_when_no_sandbox_exists_yet(
    data_dir: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session with no ``sandbox_id`` — a brand-new chat, or one whose
    sandbox was torn down — must never be asked about: the panel polls this
    route the instant a conversation opens, well before the first turn can
    mint a sandbox, and the engine cannot possibly know a chat id it has
    never seen. Proven with a transport that would hand back a real file if
    it were ever reached — the gate must mean the listing never gets there,
    not merely that this particular engine happens to 404."""
    import httpx

    import app.api.chat_session_files as mod
    from app.api import kai

    def _must_not_be_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("engine must not be called before a sandbox exists")

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(_must_not_be_called))
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))
    app = _make_app(data_dir=data_dir, chat_config=_KAI_CONFIG, sandbox_ids={CHAT_ID: None})
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body["files"] == []
    assert body["source"] == "engine"
    # Supported, not unsupported: the drawer renders supported=False as an
    # "upgrade your engine" warning, the wrong sentence for a chat the
    # reader opened seconds ago. Nothing here says the channel is absent —
    # and nothing here EVER could, since this chat has no sandbox to test
    # with. `True` is not a claim that the channel is proven; it is the
    # honest absence of a claim that it is not — see
    # test_a_legacy_chats_engine_failure_does_not_poison_a_later_sandboxless_chat
    # below for why this can never be downgraded by another chat's failure.
    assert body["supported"] is True


def test_list_under_kai_agent_with_a_sandbox_still_reaches_the_engine(
    data_dir: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The no-sandbox-yet gate must not swallow a session that already has
    one — its listing still reaches the engine, proven by an engine that
    hands back a real file the response must actually surface."""
    import httpx

    import app.api.chat_session_files as mod
    from app.api import kai

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "entries": [
                    {"name": "report.txt", "path": "report.txt", "type": "file", "size": 5},
                    {
                        "name": "events.jsonl",
                        "path": ".agnes-runtime/copilot/session-state/conversation/events.jsonl",
                        "type": "file",
                        "size": 12,
                    },
                ]
            },
        )

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(_handler))
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))
    app = _make_app(data_dir=data_dir, chat_config=_KAI_CONFIG, sandbox_ids={CHAT_ID: f"kai-engine:{CHAT_ID}"})
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "engine"
    assert body["supported"] is True
    assert {f["path"] for f in body["files"]} == {"report.txt"}


def test_download_and_save_artefact_404_under_kai_agent_without_engine(
    data_dir: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Host files must be unreachable through an engine-backed session even
    when they exist on disk — the engine (which 404s here) is the only
    source of truth for what the session produced."""
    _engine_gone(monkeypatch)
    (session_dir / "real.txt").write_bytes(b"host bytes the engine session must not serve")
    app = _make_app(data_dir=data_dir, chat_config=_KAI_CONFIG)
    client = TestClient(app)
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "real.txt"}).status_code == 404
    assert (
        client.post(f"/api/chat/sessions/{CHAT_ID}/files/save-artefact", json={"path": "real.txt"}).status_code == 404
    )
    # Path validation still runs first — same 400-before-404 ordering as host.
    assert client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "../x"}).status_code == 400


def test_config_double_without_provider_stays_on_host_path(data_dir: Path, session_dir: Path) -> None:
    """A chat_config double lacking ``provider`` (the test_chat_web_deeplink
    harness shape) must resolve to the local host path, mirroring the
    duck-typed-double rule for provider capability flags."""
    (session_dir / "hello.txt").write_bytes(b"hi")
    app = _make_app(data_dir=data_dir, chat_config=SimpleNamespace(enabled=True))
    resp = TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files")
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "host"
    assert {f["path"] for f in body["files"]} == {"hello.txt"}


def test_files_routes_are_provider_gated_defensively() -> None:
    """Source-text guard (pattern: tests/test_kai_engine_provider.py): every
    route resolves the files source via the defensive config read before any
    host-dir access, so a MagicMock/duck-typed config can never flip a test
    double onto the outbound-HTTP engine branch."""
    src = (Path(__file__).parent.parent / "app" / "api" / "chat_session_files.py").read_text()
    assert "_ENGINE_SANDBOX_PROVIDERS" in src
    assert 'getattr(chat_config, "provider", "")' in src
    for fn in (
        "async def list_session_files",
        "async def download_session_file",
        "async def save_session_file_as_artefact",
    ):
        body = src[src.index(fn) :]
        nxt = body.find("\n@router")
        body = body[: nxt if nxt != -1 else len(body)]
        assert "_files_source" in body, f"{fn} is not provider-gated"


# ---------------------------------------------------------------------------
# Download
# ---------------------------------------------------------------------------


def test_download_file(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "deck.pptx").write_bytes(b"pptx-bytes")
    resp = client.get(
        f"/api/chat/sessions/{CHAT_ID}/files/download",
        params={"path": "outputs/deck.pptx"},
    )
    assert resp.status_code == 200
    assert resp.content == b"pptx-bytes"
    assert resp.headers["x-content-type-options"] == "nosniff"
    cd = resp.headers["content-disposition"]
    assert cd.startswith("attachment")
    assert 'filename="deck.pptx"' in cd


def test_download_workspace_symlinked_file(client: TestClient, session_dir: Path) -> None:
    target = session_dir.resolve() / ".claude" / "skills" / "sales-proposal" / "deck.pptx"
    target.write_bytes(b"via-symlink")
    resp = client.get(
        f"/api/chat/sessions/{CHAT_ID}/files/download",
        params={"path": ".claude/skills/sales-proposal/deck.pptx"},
    )
    assert resp.status_code == 200
    assert resp.content == b"via-symlink"


def test_download_active_content_served_as_octet_stream(client: TestClient, session_dir: Path) -> None:
    """HTML/SVG must not come back with a renderable content type."""
    (session_dir / "page.html").write_bytes(b"<script>alert(1)</script>")
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "page.html"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/octet-stream")


@pytest.mark.parametrize(
    "name",
    ["分析報告.docx", "отчёт.pptx", "résumé.pdf", "report 📊.xlsx", "quarterly report.csv"],
)
def test_download_non_ascii_filename(client: TestClient, session_dir: Path, name: str) -> None:
    """A filename the agent chose may contain any code point.

    Starlette encodes header values as latin-1, so interpolating such a name
    straight into ``filename="…"`` raises UnicodeEncodeError while the
    response is built and the download 500s. The header must use the RFC 5987
    extended form whenever the raw name would not survive verbatim (same
    shapes Starlette's own ``FileResponse(filename=…)`` emits).
    """
    from urllib.parse import quote

    (session_dir / name).write_bytes(b"payload")
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": name})
    assert resp.status_code == 200
    assert resp.content == b"payload"
    cd = resp.headers["content-disposition"]
    assert cd.startswith("attachment")
    assert f"filename*=utf-8''{quote(name)}" in cd
    # Whatever we emit must be latin-1 encodable — that is the ASGI constraint
    # the naive interpolation violated.
    cd.encode("latin-1")


def test_download_ascii_filename_keeps_plain_form(client: TestClient, session_dir: Path) -> None:
    """A plain ASCII name stays in the widely-understood unextended form."""
    (session_dir / "deck.pptx").write_bytes(b"x")
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "deck.pptx"})
    assert resp.status_code == 200
    assert resp.headers["content-disposition"] == 'attachment; filename="deck.pptx"'


@pytest.mark.parametrize(
    "bad",
    ["../../../etc/passwd", "/etc/passwd", "..", "a/../../b.txt", "", "a\\..\\b"],
)
def test_download_rejects_traversal(client: TestClient, bad: str) -> None:
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": bad})
    assert resp.status_code == 400, f"{bad!r} -> {resp.status_code}"


def test_download_escaping_symlink_404(client: TestClient, session_dir: Path, data_dir: Path) -> None:
    secret = data_dir / "state"
    secret.mkdir()
    (secret / "system.duckdb").write_bytes(b"top-secret")
    (session_dir / "steal.txt").symlink_to(secret / "system.duckdb")
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "steal.txt"})
    assert resp.status_code == 404


def test_download_missing_file_404(client: TestClient) -> None:
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "nope.txt"})
    assert resp.status_code == 404


def test_download_directory_404(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    resp = client.get(f"/api/chat/sessions/{CHAT_ID}/files/download", params={"path": "outputs"})
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Save to Library (artifact)
# ---------------------------------------------------------------------------


def test_save_artefact_creates_single_file_artefact(client: TestClient, session_dir: Path) -> None:
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "notes.md").write_bytes(b"# session notes")
    resp = client.post(
        f"/api/chat/sessions/{CHAT_ID}/files/save-artefact",
        json={"path": "outputs/notes.md"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["artefact_slug"]
    assert body["library_url"] == f"/library/{body['artefact_slug']}"

    from src.repositories import file_corpora_repo

    row = file_corpora_repo().get_by_slug(body["artefact_slug"])
    assert row is not None
    assert row["created_by"] == TEST_USER["id"]


def test_save_artefact_unsupported_extension_415(client: TestClient, session_dir: Path) -> None:
    (session_dir / "blob.xyz").write_bytes(b"???")
    resp = client.post(
        f"/api/chat/sessions/{CHAT_ID}/files/save-artefact",
        json={"path": "blob.xyz"},
    )
    assert resp.status_code == 415


def test_save_artefact_traversal_400_and_missing_404(client: TestClient) -> None:
    assert (
        client.post(
            f"/api/chat/sessions/{CHAT_ID}/files/save-artefact",
            json={"path": "../secret.txt"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/chat/sessions/{CHAT_ID}/files/save-artefact",
            json={"path": "missing.md"},
        ).status_code
        == 404
    )


# ---------------------------------------------------------------------------
# Preview (#1611 follow-up) — "did it build the deck I asked for?"
#
# The complaint that motivated these: asked for a PowerPoint, the agent built
# one and the drawer could say nothing about it but its name and byte count.
# A .pptx has no browser renderer, so the server sends the deck's words.
# ---------------------------------------------------------------------------


def _pptx_bytes(*slides: tuple[str, list[str]]) -> bytes:
    """A minimal but structurally real .pptx — one part per slide, DrawingML
    paragraphs and text runs, deliberately numbered out of archive order so a
    test proves the deck is returned in SLIDE order and not zip order."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for number, (title, lines) in reversed(list(enumerate(slides, start=1))):
            paragraphs = "".join(f"<a:p><a:r><a:t>{text}</a:t></a:r></a:p>" for text in [title, *lines] if text)
            zf.writestr(
                f"ppt/slides/slide{number}.xml",
                '<?xml version="1.0"?><p:sld xmlns:p="p" xmlns:a="a"><p:cSld><p:spTree>'
                f"<p:sp><p:txBody>{paragraphs}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
            )
        zf.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


def _preview(client: TestClient, path: str):
    return client.get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": path})


def test_preview_reads_a_pptx_slide_by_slide(client: TestClient, session_dir: Path) -> None:
    """The headline case. The reader gets the deck's contents without a
    download and without PowerPoint."""
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "engagement_type_breakdown.pptx").write_bytes(
        _pptx_bytes(
            ("Engagement Type Breakdown", ["Current Portfolio Overview"]),
            ("Full Portfolio", ["All 30 engagement types", "Two-column table"]),
        )
    )

    body = _preview(client, "outputs/engagement_type_breakdown.pptx").json()
    assert body["kind"] == "slides"
    assert body["source"] == "extracted"
    assert body["truncated"] is False
    assert [s["index"] for s in body["slides"]] == [1, 2]
    assert body["slides"][0]["title"] == "Engagement Type Breakdown"
    assert body["slides"][0]["lines"] == ["Current Portfolio Overview"]
    assert body["slides"][1]["lines"] == ["All 30 engagement types", "Two-column table"]


@pytest.mark.parametrize("extension", ["pptx", "xlsx", "docx"])
def test_preview_of_a_misnamed_office_file_is_none_not_500(
    client: TestClient, session_dir: Path, extension: str
) -> None:
    (session_dir / f"broken.{extension}").write_bytes(b"this is not a zip archive")

    body = _preview(client, f"broken.{extension}").json()
    assert body["kind"] == "none"
    assert "download" in body["reason"].lower()


def test_preview_of_a_textual_file_returns_its_own_bytes(client: TestClient, session_dir: Path) -> None:
    (session_dir / "notes.md").write_text("# Q3\n\nRevenue up 12%.")

    body = _preview(client, "notes.md").json()
    assert body["kind"] == "text"
    assert body["source"] == "file"
    assert "Revenue up 12%." in body["text"]


def test_preview_truncates_a_long_textual_file_and_says_so(client: TestClient, session_dir: Path) -> None:
    from app.api.chat_session_files import _PREVIEW_MAX_CHARS

    (session_dir / "big.csv").write_text("x" * (_PREVIEW_MAX_CHARS + 500))

    body = _preview(client, "big.csv").json()
    assert body["truncated"] is True
    assert len(body["text"]) == _PREVIEW_MAX_CHARS


def test_preview_points_an_image_at_the_raw_viewer_without_reading_it(client: TestClient, session_dir: Path) -> None:
    """The browser fetches these bytes itself — the preview endpoint must not
    slurp a 20 MB PNG into memory just to say "it's an image"."""
    (session_dir / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)

    body = _preview(client, "chart.png").json()
    assert body["kind"] == "image"
    assert body["raw_url"] == f"/api/chat/sessions/{CHAT_ID}/files/raw?path=chart.png"
    assert body["text"] is None


def _xlsx_bytes(*sheets: tuple[str, list[list[str]]]) -> bytes:
    """A minimal but structurally real .xlsx — a workbook part naming the tabs
    in order, its relationship part, and one worksheet part each, every value
    written as an inline string so the fixture needs no shared-string table.
    Parts are written in REVERSE so a test proves the workbook's tab order
    wins over the archive's."""
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        tabs = "".join(
            f'<sheet name="{name}" sheetId="{n}" r:id="rId{n}"/>' for n, (name, _) in enumerate(sheets, start=1)
        )
        zf.writestr(
            "xl/workbook.xml",
            f'<?xml version="1.0"?><workbook xmlns:r="r"><sheets>{tabs}</sheets></workbook>',
        )
        rels = "".join(
            f'<Relationship Id="rId{n}" Type="t" Target="worksheets/sheet{n}.xml"/>' for n in range(1, len(sheets) + 1)
        )
        zf.writestr("xl/_rels/workbook.xml.rels", f'<?xml version="1.0"?><Relationships>{rels}</Relationships>')
        for number, (_, rows) in reversed(list(enumerate(sheets, start=1))):
            body = ""
            for r, cells in enumerate(rows, start=1):
                cs = "".join(
                    f'<c r="{chr(65 + c)}{r}" t="inlineStr"><is><t>{value}</t></is></c>'
                    for c, value in enumerate(cells)
                    if value
                )
                body += f'<row r="{r}">{cs}</row>'
            zf.writestr(
                f"xl/worksheets/sheet{number}.xml",
                f'<?xml version="1.0"?><worksheet xmlns="x"><sheetData>{body}</sheetData></worksheet>',
            )
        zf.writestr("[Content_Types].xml", "<Types/>")
    return buf.getvalue()


def test_preview_reads_an_xlsx_sheet_by_sheet(client: TestClient, session_dir: Path) -> None:
    """The workbook half of the same complaint (#1975): the prompt tells an
    agent an `.xlsx` is a deliverable, so a spreadsheet it built must be
    glanceable in the drawer rather than answering "no preview for '.xlsx'"."""
    (session_dir / "outputs").mkdir()
    (session_dir / "outputs" / "q3-revenue.xlsx").write_bytes(
        _xlsx_bytes(
            ("Q3 Revenue", [["Region", "Revenue"], ["EMEA", "1250000"], ["AMER", "980000"]]),
            ("Notes", [["draft"]]),
        )
    )

    body = _preview(client, "outputs/q3-revenue.xlsx").json()
    assert body["kind"] == "sheets"
    assert body["source"] == "extracted"
    assert body["truncated"] is False
    assert [s["name"] for s in body["sheets"]] == ["Q3 Revenue", "Notes"]
    assert body["sheets"][0]["rows"] == [
        ["Region", "Revenue"],
        ["EMEA", "1250000"],
        ["AMER", "980000"],
    ]
    assert body["sheets"][0]["truncated"] is False
    assert body["slides"] is None


def test_preview_of_an_unpreviewable_format_says_download_it(client: TestClient, session_dir: Path) -> None:
    (session_dir / "data.parquet").write_bytes(b"PAR1")

    body = _preview(client, "data.parquet").json()
    assert body["kind"] == "none"
    assert ".parquet" in body["reason"]


def test_preview_refuses_the_same_paths_the_download_route_does(client: TestClient) -> None:
    assert _preview(client, "../secret.txt").status_code == 400
    assert _preview(client, "/etc/passwd").status_code == 400
    assert _preview(client, "missing.pptx").status_code == 404


def test_preview_404s_for_a_session_the_caller_does_not_own(data_dir: Path, session_dir: Path) -> None:
    app = _make_app(data_dir=data_dir, sessions={CHAT_ID: OTHER_USER["email"]})
    assert (
        TestClient(app).get(f"/api/chat/sessions/{CHAT_ID}/files/preview", params={"path": "notes.md"}).status_code
        == 404
    )


def test_preview_declines_a_file_too_large_to_glance_at(client: TestClient, session_dir: Path, monkeypatch) -> None:
    import app.api.chat_session_files as mod

    monkeypatch.setattr(mod, "_PREVIEW_MAX_BYTES", 16)
    (session_dir / "huge.md").write_text("x" * 64)

    body = _preview(client, "huge.md").json()
    assert body["kind"] == "none"
    assert "download" in body["reason"].lower()


# ---------------------------------------------------------------------------
# Raw viewer — the ONE route in this module that does not force an attachment
# ---------------------------------------------------------------------------


def _raw(client: TestClient, path: str):
    return client.get(f"/api/chat/sessions/{CHAT_ID}/files/raw", params={"path": path})


def test_raw_serves_an_allowlisted_image_inline_and_framable_by_us(client: TestClient, session_dir: Path) -> None:
    (session_dir / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")

    resp = _raw(client, "chart.png")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert resp.headers["content-disposition"].startswith("inline")
    assert resp.headers["x-content-type-options"] == "nosniff"
    # The app-wide default is DENY/'none'; the modal's iframe needs SELF.
    assert resp.headers["x-frame-options"] == "SAMEORIGIN"
    assert "frame-ancestors 'self'" in resp.headers["content-security-policy"]


def test_raw_refuses_active_content_outright(client: TestClient, session_dir: Path) -> None:
    """The whole reason this route can serve inline at all is that its media
    map is closed. An agent-authored .html or .svg served inline from our own
    origin is stored XSS against the person reading the drawer — so there is
    no inline route for them at all, and `…/preview` shows them as source."""
    (session_dir / "evil.html").write_text("<script>alert(1)</script>")
    (session_dir / "evil.svg").write_text('<svg onload="alert(1)"/>')

    for name in ("evil.html", "evil.svg"):
        assert _raw(client, name).status_code == 415

    body = _preview(client, "evil.html").json()
    assert body["kind"] == "text"
    assert body["raw_url"] is None
    assert "<script>" in body["text"]


def test_raw_refuses_a_pptx_rather_than_streaming_it_inline(client: TestClient, session_dir: Path) -> None:
    (session_dir / "deck.pptx").write_bytes(_pptx_bytes(("Title", [])))
    assert _raw(client, "deck.pptx").status_code == 415


def test_raw_enforces_containment_and_ownership(data_dir: Path, session_dir: Path, client: TestClient) -> None:
    assert _raw(client, "../secret.png").status_code == 400
    assert _raw(client, "missing.png").status_code == 404

    other = TestClient(_make_app(data_dir=data_dir, sessions={CHAT_ID: OTHER_USER["email"]}))
    assert other.get(f"/api/chat/sessions/{CHAT_ID}/files/raw", params={"path": "chart.png"}).status_code == 404


def test_a_legacy_chats_engine_failure_does_not_poison_a_later_sandboxless_chat(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The bug a prior version of this fix had: a legacy ``chat_<hex>``
    session (minted before the instance's provider switched to
    ``kai-agent``) carries a ``sandbox_id`` too — ``KaiEngineProvider.
    _handle`` mints a (dead) handle for a malformed legacy id, and the
    manager persists every spawned handle before the engine ever creates a
    chat. So this chat's listing DOES reach the engine and DOES 400 at the
    root — evidence about that one chat's id, never about the engine. A
    second, unrelated chat on the SAME engine that has not spawned a sandbox
    yet must report the same optimistic ``supported=True`` it always would,
    regardless of what the legacy chat's own request just answered — there
    must be no shared, poisonable state between them."""
    import httpx

    from app.api import chat_session_files as mod
    from app.api import kai

    legacy_chat_id = "chat_deadbeef00"
    fresh_chat_id = "0b8a1c9e-7d2f-4e5a-9c3b-1f2e3d4c5b6a"

    def _handler(request: httpx.Request) -> httpx.Response:
        # The engine's real behavior for a malformed legacy id: 400 at the
        # listing root, well-formed error body and all.
        return httpx.Response(400, json={"error": {"type": "KaiError", "message": "invalid chat id"}})

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(_handler))
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))
    app = _make_app(
        data_dir=data_dir,
        chat_config=_KAI_CONFIG,
        sessions={legacy_chat_id: TEST_USER["email"], fresh_chat_id: TEST_USER["email"]},
        sandbox_ids={legacy_chat_id: f"kai-engine:{legacy_chat_id}", fresh_chat_id: None},
    )
    client = TestClient(app)

    legacy = client.get(f"/api/chat/sessions/{legacy_chat_id}/files").json()
    assert legacy["supported"] is False  # honest about THIS chat's own failed listing

    fresh = client.get(f"/api/chat/sessions/{fresh_chat_id}/files").json()
    assert fresh["supported"] is True  # unaffected by the legacy chat's failure


def test_traceback_suppression_lifts_after_a_recovery(monkeypatch):
    """fail → success → fail must log the stack twice. Without the reset the
    first outage silenced every later one for the life of the process, and
    nothing pinned that, so the suppression could quietly become permanent
    again."""
    from app.api import chat_session_files as mod

    monkeypatch.setattr(mod, "_ENGINE_LISTING_FAILURE_LOGGED", type(mod._ENGINE_LISTING_FAILURE_LOGGED)())
    chat = "11111111-1111-1111-1111-111111111111"
    assert mod._first_engine_listing_failure(chat) is True
    assert mod._first_engine_listing_failure(chat) is False
    mod._engine_listing_recovered(chat)
    assert mod._first_engine_listing_failure(chat) is True


def test_an_id_that_is_not_a_safe_path_segment_is_a_404(data_dir: Path):
    from app.chat.workdir import _safe_email_dir

    bad = "x.y"
    sdir = data_dir / "users" / _safe_email_dir(TEST_USER["email"]) / "sessions" / bad
    (sdir / "outputs").mkdir(parents=True)
    (sdir / "outputs" / "report.txt").write_text("secret")
    client = TestClient(_make_app(data_dir=data_dir, sessions={bad: TEST_USER["email"]}))
    assert client.get(f"/api/chat/sessions/{bad}/files").status_code == 404
    r = client.get(f"/api/chat/sessions/{bad}/files/download", params={"path": "outputs/report.txt"})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "route",
    [
        "files",
        "files/download?path=outputs/report.txt",
        "files/preview?path=outputs/report.txt",
        "files/raw?path=a.txt",
    ],
)
def test_an_unsafe_id_never_reaches_the_engine(data_dir: Path, monkeypatch, route: str):
    import httpx

    import app.api.chat_session_files as mod
    from app.api import kai

    def _must_not_be_called(request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unsafe session id must not reach the engine")

    monkeypatch.setattr(mod, "_ENGINE_TRANSPORT", httpx.MockTransport(_must_not_be_called))
    monkeypatch.setattr(kai, "mint_engine_session_token", lambda email, chat_id: ("jwt", 0))
    bad = "x.y"
    app = _make_app(data_dir=data_dir, chat_config=_KAI_CONFIG, sessions={bad: TEST_USER["email"]})
    assert TestClient(app).get(f"/api/chat/sessions/{bad}/{route}").status_code == 404


def _thumb(client: TestClient, path: str):
    return client.get(f"/api/chat/sessions/{CHAT_ID}/files/thumb", params={"path": path})


def _png_bytes(size: tuple[int, int] = (1200, 600)) -> bytes:
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", size, "red").save(buf, format="PNG")
    return buf.getvalue()


def test_thumb_serves_a_downscaled_webp(client: TestClient, session_dir: Path) -> None:
    from io import BytesIO

    from PIL import Image

    (session_dir / "pic.png").write_bytes(_png_bytes())
    resp = _thumb(client, "pic.png")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/webp"
    assert resp.headers["content-disposition"].startswith("inline")
    assert "pic.webp" in resp.headers["content-disposition"]
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["cache-control"] == "private, no-store"
    assert Image.open(BytesIO(resp.content)).size == (480, 240)


def test_thumb_refuses_other_extensions(client: TestClient, session_dir: Path) -> None:
    (session_dir / "doc.pdf").write_bytes(b"%PDF-1.4")
    (session_dir / "evil.svg").write_text("<svg/>")
    assert _thumb(client, "doc.pdf").status_code == 415
    assert _thumb(client, "evil.svg").status_code == 415


def test_thumb_corrupt_image_is_422(client: TestClient, session_dir: Path) -> None:
    (session_dir / "bad.png").write_bytes(b"not a png")
    assert _thumb(client, "bad.png").status_code == 422


def test_thumb_animated_gif_is_415_animated(client: TestClient, session_dir: Path) -> None:
    from io import BytesIO

    from PIL import Image

    frames = [Image.new("RGB", (20, 20), c) for c in ("red", "blue")]
    buf = BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=50, loop=0)
    (session_dir / "anim.gif").write_bytes(buf.getvalue())
    resp = _thumb(client, "anim.gif")
    assert resp.status_code == 415
    assert resp.json()["detail"] == "animated"


def test_thumb_source_over_the_byte_cap_is_413(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import chat_session_files

    monkeypatch.setattr(chat_session_files, "_THUMBNAIL_MAX_SOURCE_BYTES", 10)
    (session_dir / "pic.png").write_bytes(_png_bytes())
    assert _thumb(client, "pic.png").status_code == 413


def test_thumb_enforces_containment_and_ownership(data_dir: Path, session_dir: Path, client: TestClient) -> None:
    (session_dir / "pic.png").write_bytes(_png_bytes())
    assert _thumb(client, "../secret.png").status_code == 400
    assert _thumb(client, "missing.png").status_code == 404
    other = TestClient(_make_app(data_dir=data_dir, sessions={CHAT_ID: OTHER_USER["email"]}))
    assert other.get(f"/api/chat/sessions/{CHAT_ID}/files/thumb", params={"path": "pic.png"}).status_code == 404


def test_thumb_is_503_when_the_gate_is_saturated(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import chat_session_files
    from app.chat.thumbnail_gate import ThumbnailGate

    gate = ThumbnailGate(workers=1, waiters=0, timeout=0.05)
    monkeypatch.setattr(chat_session_files, "_THUMBNAIL_GATE", gate)
    (session_dir / "pic.png").write_bytes(_png_bytes())
    gate._sem.acquire()
    assert _thumb(client, "pic.png").status_code == 503
    gate._sem.release()
    assert _thumb(client, "pic.png").status_code == 200


def test_thumb_releases_its_permit_after_every_outcome(
    client: TestClient, session_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.api import chat_session_files
    from app.chat.thumbnail_gate import ThumbnailGate

    gate = ThumbnailGate(workers=1, waiters=0, timeout=0.05)
    monkeypatch.setattr(chat_session_files, "_THUMBNAIL_GATE", gate)
    (session_dir / "bad.png").write_bytes(b"nope")
    (session_dir / "pic.png").write_bytes(_png_bytes())
    assert _thumb(client, "bad.png").status_code == 422
    assert _thumb(client, "missing.png").status_code == 404
    assert _thumb(client, "pic.png").status_code == 200


@pytest.mark.parametrize(
    "relative",
    [
        ".agnes/native-session.sqlite3",
        ".agnes/native-session.sqlite3-wal",
        ".agnes/native-session.sqlite3-shm",
        ".agnes/skills/example/SKILL.md",
        ".agnes-runtime/copilot/session-state/conversation/events.jsonl",
    ],
)
def test_native_runtime_state_is_not_a_deliverable(client: TestClient, session_dir: Path, relative: str) -> None:
    private = session_dir / relative
    private.parent.mkdir(parents=True, exist_ok=True)
    private.write_bytes(b"private runtime state")
    output = session_dir / "outputs" / "report.csv"
    output.parent.mkdir()
    output.write_bytes(b"value\n7\n")
    ordinary = session_dir / ".personal-notes.txt"
    ordinary.write_bytes(b"user notes")
    base = f"/api/chat/sessions/{CHAT_ID}/files"

    for route in ("download", "preview", "raw"):
        assert client.get(f"{base}/{route}", params={"path": relative}).status_code == 404
    for route in ("save-artefact", "publish"):
        assert client.post(f"{base}/{route}", json={"path": relative}).status_code == 404
    listed = client.get(base)
    assert listed.status_code == 200
    assert {entry["path"] for entry in listed.json()["files"]} == {"outputs/report.csv", ".personal-notes.txt"}
    assert client.get(f"{base}/download", params={"path": "outputs/report.csv"}).content == output.read_bytes()
    assert client.get(f"{base}/download", params={"path": ordinary.name}).content == ordinary.read_bytes()
    assert private.read_bytes() == b"private runtime state"


@pytest.mark.parametrize(
    ("root", "relative"),
    [
        (".agnes", "skills/example/SKILL.md"),
        (".agnes-runtime", "copilot/session-state/conversation/events.jsonl"),
    ],
)
@pytest.mark.parametrize("location", ["session", "workspace", "linked-root"])
def test_native_runtime_state_cannot_be_exposed_through_aliases(
    client: TestClient, session_dir: Path, root: str, relative: str, location: str
) -> None:
    workspace = (session_dir / ".claude").resolve().parent
    private_root = workspace / root if location == "workspace" else session_dir / root
    if location == "linked-root":
        private_root = workspace / "runtime-state"
        (session_dir / root).symlink_to(private_root, target_is_directory=True)
    private = private_root / relative
    private.parent.mkdir(parents=True)
    private.write_bytes(b"private runtime instructions")
    (session_dir / "state-alias").symlink_to(private_root, target_is_directory=True)
    (session_dir / "export.md").symlink_to(private)
    ordinary = session_dir / "notes.txt"
    ordinary.write_bytes(b"user notes")
    base = f"/api/chat/sessions/{CHAT_ID}/files"

    for path in (f"state-alias/{relative}", "export.md"):
        for route in ("download", "preview"):
            assert client.get(f"{base}/{route}", params={"path": path}).status_code == 404
        for route in ("save-artefact", "publish"):
            assert client.post(f"{base}/{route}", json={"path": path}).status_code == 404
    listed = client.get(base)
    assert listed.status_code == 200
    assert {entry["path"] for entry in listed.json()["files"]} == {ordinary.name}
    assert client.get(f"{base}/download", params={"path": ordinary.name}).content == ordinary.read_bytes()
    assert private.read_bytes() == b"private runtime instructions"


@pytest.mark.parametrize(
    ("provider", "sandbox_id", "expected"),
    [("docker", "kai-engine:chat_filestest01", "host"), ("kai-agent", "agnes-chatsbx-chat-123", "host")],
)
def test_files_follow_the_existing_sandbox_after_an_instance_runtime_switch(
    data_dir, session_dir, monkeypatch, provider, sandbox_id, expected
):
    from fastapi import Response

    from app.api import chat_session_files as files

    output = session_dir / "outputs" / "report.csv"
    output.parent.mkdir()
    output.write_bytes(b"host file")

    async def listing(user, chat_id, cfg):
        return files.SessionFilesResponse(
            files=[files.SessionFileEntry(path="outputs/report.csv", name="report.csv", size_bytes=11)],
            truncated=False,
            source="engine",
        )

    async def download(user, chat_id, rel, cfg):
        return Response(b"engine file")

    monkeypatch.setattr(files, "_list_engine_files", listing)
    monkeypatch.setattr(files, "_download_engine_file", download)
    config = SimpleNamespace(provider=provider, kai_agent_url="http://engine.invalid")
    app = _make_app(data_dir=data_dir, chat_config=config, sandbox_ids={CHAT_ID: sandbox_id})
    client = TestClient(app)
    base = f"/api/chat/sessions/{CHAT_ID}/files"
    response = client.get(base)
    assert response.status_code == 200
    assert response.json()["source"] == expected
    downloaded = client.get(base + "/download", params={"path": "outputs/report.csv"})
    assert downloaded.status_code == 200
    assert downloaded.content == (b"engine file" if expected == "engine" else b"host file")
    assert config.provider == provider
