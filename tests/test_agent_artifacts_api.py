"""`app.chat.artifact_harvest.harvest_session_artifacts` +
`GET /api/v1/sessions/{id}/artifacts` + `GET .../artifacts/{artifact_id}`
(V1b Task 5).

Harvest unit tests fake the sandbox at the file-API seam (`handle.files.list`
/ `handle.files.read` — the provider file-API shape, see `_SandboxFiles` in
`app/chat/docker_provider.py`) and the object store / repo at their module-level
factory functions in `app.chat.artifact_harvest` — these are NOT
chat-sandbox integration tests, there is no real sandbox involved
anywhere in this file.

API tests reuse the `env`/`FakeManager`/agent-PAT helpers pattern from
`tests/test_agent_sessions_api.py`: real `chat_session_repo()`-backed
sessions, real `agent_artifacts_repo()` rows, a fake `object_store()`.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Fakes for harvest_session_artifacts unit tests
# ---------------------------------------------------------------------------


class FakeEntry:
    def __init__(self, name: str, is_dir: bool = False) -> None:
        self.name = name
        self.type = "DIR" if is_dir else "FILE"


class FakeFilesAPI:
    """Fakes the provider `sandbox.files` surface (`.list`/`.read`) at the shape
    `app.chat.artifact_harvest` actually calls it with — NOT a filesystem.
    """

    def __init__(self, outputs: dict[str, bytes] | None = None, raise_on_list: bool = False) -> None:
        self._outputs = outputs or {}
        self._raise_on_list = raise_on_list
        self.read_calls: list[str] = []

    async def list(self, path: str) -> list[FakeEntry]:
        if self._raise_on_list:
            raise FileNotFoundError(path)
        return [FakeEntry(name) for name in self._outputs]

    async def read(self, path: str, format: str = "bytes") -> bytes:
        self.read_calls.append(path)
        raw_name = path.split("/outputs/", 1)[-1]
        return self._outputs[raw_name]


class FakeHandle:
    """Fakes a sandbox handle at the one surface `harvest_session_artifacts`
    touches: `.files`."""

    def __init__(self, outputs: dict[str, bytes] | None = None, raise_on_list: bool = False) -> None:
        self.files = FakeFilesAPI(outputs=outputs, raise_on_list=raise_on_list)


class FakeObjectStore:
    can_presign = True

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self.objects[key] = (data, md5)

    def get_bytes(self, key: str):
        entry = self.objects.get(key)
        return entry[0] if entry else None

    def presign_get(self, key: str, ttl_s: int = 900) -> str:
        return f"https://fake-object-store.example/{key}?ttl={ttl_s}"

    def last_modified(self, key: str):
        return None


class FakeArtifactsRepo:
    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def create(
        self,
        id,
        session_id,
        agent_id,
        owner_user_id,
        filename,
        object_key,
        size_bytes,
        content_type,
        md5,
        turn_id=None,
    ) -> None:
        self.rows[id] = {
            "id": id,
            "session_id": session_id,
            "agent_id": agent_id,
            "owner_user_id": owner_user_id,
            "filename": filename,
            "object_key": object_key,
            "size_bytes": size_bytes,
            "content_type": content_type,
            "md5": md5,
            "turn_id": turn_id,
            "created_at": datetime.now(UTC),
        }

    def get(self, id):
        return self.rows.get(id)

    def list_for_session(self, session_id):
        return [r for r in self.rows.values() if r["session_id"] == session_id]


@pytest.fixture
def fake_store(monkeypatch):
    import app.chat.artifact_harvest as ah

    store = FakeObjectStore()
    monkeypatch.setattr(ah, "object_store", lambda: store)
    return store


@pytest.fixture
def fake_repo(monkeypatch):
    import app.chat.artifact_harvest as ah

    repo = FakeArtifactsRepo()
    monkeypatch.setattr(ah, "agent_artifacts_repo", lambda: repo)
    return repo


# ---------------------------------------------------------------------------
# harvest_session_artifacts — unit tests
# ---------------------------------------------------------------------------


def test_harvest_two_files_creates_two_rows(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"report.csv": b"a,b,c\n1,2,3\n", "summary.txt": b"done"})
    result = asyncio.run(harvest_session_artifacts("sess-1", "agent-1", "owner-1", handle))

    assert len(result) == 2
    filenames = {r["filename"] for r in result}
    assert filenames == {"report.csv", "summary.txt"}
    for r in result:
        assert r["md5"]
        # Content-addressed: the digest sits between the session and the name,
        # so a later version of the same filename cannot overwrite these bytes.
        key = f"agent-artifacts/sess-1/{r['md5']}/{r['filename']}"
        assert r["object_key"] == key
        assert key in fake_store.objects
    assert len(fake_repo.rows) == 2
    for row in fake_repo.rows.values():
        assert row["object_key"].startswith("agent-artifacts/sess-1/")
        assert row["session_id"] == "sess-1"
        assert row["agent_id"] == "agent-1"
        assert row["owner_user_id"] == "owner-1"


def test_harvest_md5_matches_content(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    data = b"hello world"
    handle = FakeHandle(outputs={"hello.txt": data})
    result = asyncio.run(harvest_session_artifacts("sess-md5", None, "owner-1", handle))
    assert len(result) == 1
    assert result[0]["md5"] == hashlib.md5(data).hexdigest()


def test_harvest_missing_outputs_dir_returns_empty_no_error(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(raise_on_list=True)
    result = asyncio.run(harvest_session_artifacts("sess-2", None, "owner-1", handle))
    assert result == []
    assert fake_repo.rows == {}


def test_harvest_empty_outputs_dir_returns_empty(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={})
    result = asyncio.run(harvest_session_artifacts("sess-3", None, "owner-1", handle))
    assert result == []


def test_harvest_object_store_none_returns_empty_no_raise(monkeypatch, fake_repo):
    import app.chat.artifact_harvest as ah
    from app.chat.artifact_harvest import harvest_session_artifacts

    monkeypatch.setattr(ah, "object_store", lambda: None)
    handle = FakeHandle(outputs={"a.txt": b"1"})
    result = asyncio.run(harvest_session_artifacts("sess-4", None, "owner-1", handle))
    assert result == []
    assert fake_repo.rows == {}


def test_harvest_skips_oversize_file(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"small.txt": b"ok", "big.bin": b"x" * 100})
    result = asyncio.run(harvest_session_artifacts("sess-5", None, "owner-1", handle, max_bytes=50))
    assert len(result) == 1
    assert result[0]["filename"] == "small.txt"
    assert "agent-artifacts/sess-5/big.bin" not in fake_store.objects


def test_harvest_stops_after_max_files_cap(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"a.txt": b"1", "b.txt": b"2", "c.txt": b"3"})
    result = asyncio.run(harvest_session_artifacts("sess-6", None, "owner-1", handle, max_files=2))
    assert len(result) == 2


def test_harvest_byte_cap_is_cumulative_per_session(fake_store, fake_repo):
    """max_bytes must bound the SUM of bytes harvested this call, not each
    file individually — three 4-byte files with max_bytes=10 should stop
    after two (8 bytes), skipping the third rather than allowing all three
    (12 bytes total) through just because each is under the cap alone."""
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(
        outputs={"a.txt": b"aaaa", "b.txt": b"bbbb", "c.txt": b"cccc"},
    )
    result = asyncio.run(harvest_session_artifacts("sess-cumulative", None, "owner-1", handle, max_bytes=10))

    assert len(result) == 2
    total = sum(r["size_bytes"] for r in result)
    assert total <= 10
    harvested_names = {r["filename"] for r in result}
    assert harvested_names.issubset({"a.txt", "b.txt", "c.txt"})
    assert len(fake_repo.rows) == 2


def test_harvest_sanitizes_path_traversal_filename(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"../evil": b"pwned"})
    result = asyncio.run(harvest_session_artifacts("sess-7", None, "owner-1", handle))
    assert len(result) == 1
    assert result[0]["filename"] == "evil"
    assert result[0]["object_key"] == f"agent-artifacts/sess-7/{result[0]['md5']}/evil"


def test_harvest_strips_crlf_from_filename(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"evil\r\nX-Injected: true": b"data"})
    result = asyncio.run(harvest_session_artifacts("sess-8", None, "owner-1", handle))
    assert len(result) == 1
    assert "\r" not in result[0]["filename"]
    assert "\n" not in result[0]["filename"]


def test_sanitize_filename_strips_double_quote():
    """A raw filename containing `"` must not survive into the sanitized
    basename — otherwise a Content-Disposition header built as
    `filename="{name}"` breaks out of the quoted string early."""
    from app.chat.artifact_harvest import sanitize_filename

    assert '"' not in sanitize_filename('a".txt')
    assert '"' not in sanitize_filename('evil".txt"; x=y')


def test_harvest_twice_dedupes_unchanged_content(fake_store, fake_repo):
    """Re-harvesting a session (every turn end, then again at DELETE
    teardown) must not create a second `agent_artifacts` row for content it
    already harvested — one row per (filename, md5), not one per call."""
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"report.csv": b"a,b,c\n1,2,3\n"})

    first = asyncio.run(harvest_session_artifacts("sess-dedupe", None, "owner-1", handle))
    assert len(first) == 1

    second = asyncio.run(harvest_session_artifacts("sess-dedupe", None, "owner-1", handle))
    assert second == []

    assert len(fake_repo.rows) == 1
    assert {r["object_key"] for r in fake_repo.rows.values()} == {first[0]["object_key"]}


def test_a_rewritten_output_file_is_harvested_again_as_a_new_version(fake_store, fake_repo):
    """Devin review round 6: dedup by object key alone meant a later turn
    that OVERWROTE `outputs/report.csv` was skipped before its bytes were
    ever read — every download kept serving the first version, permanently.
    Dedup is on the content now, and the new version gets its own key so it
    cannot overwrite the bytes the earlier row points at."""
    from app.chat.artifact_harvest import harvest_session_artifacts

    handle = FakeHandle(outputs={"report.csv": b"draft"})
    first = asyncio.run(harvest_session_artifacts("sess-rewrite", None, "owner-1", handle))
    assert len(first) == 1

    handle.files._outputs["report.csv"] = b"final report"  # the next turn overwrites it
    second = asyncio.run(harvest_session_artifacts("sess-rewrite", None, "owner-1", handle))

    assert len(second) == 1, "the overwritten file was skipped — the download would stay stale"
    assert second[0]["filename"] == "report.csv"
    assert second[0]["object_key"] != first[0]["object_key"]
    assert fake_store.objects[second[0]["object_key"]][0] == b"final report"
    assert fake_store.objects[first[0]["object_key"]][0] == b"draft", "the earlier version was overwritten"
    assert len(fake_repo.rows) == 2, "the listing must show the new version alongside the old"

    # And a third harvest with nothing changed adds nothing.
    assert asyncio.run(harvest_session_artifacts("sess-rewrite", None, "owner-1", handle)) == []
    assert len(fake_repo.rows) == 2


def test_harvest_handle_without_files_api_returns_empty(fake_store, fake_repo):
    from app.chat.artifact_harvest import harvest_session_artifacts

    class NoFilesHandle:
        pass

    result = asyncio.run(harvest_session_artifacts("sess-9", None, "owner-1", NoFilesHandle()))
    assert result == []


def test_caps_from_manager_reads_chat_config():
    from app.chat.artifact_harvest import caps_from_manager

    class FakeConfig:
        agent_api_artifact_max_bytes = 123
        agent_api_artifact_max_files = 4

    class FakeManagerWithConfig:
        _config = FakeConfig()

    assert caps_from_manager(FakeManagerWithConfig()) == {"max_bytes": 123, "max_files": 4}


def test_caps_from_manager_empty_dict_when_no_config():
    from app.chat.artifact_harvest import caps_from_manager

    class BareManager:
        pass

    assert caps_from_manager(BareManager()) == {}


# ---------------------------------------------------------------------------
# API tests — GET /api/v1/sessions/{id}/artifacts (+/{artifact_id})
# ---------------------------------------------------------------------------


class FakeManager:
    """Minimal manager fake — only `create_session` is exercised by these
    tests (list/download don't touch the manager at all)."""

    async def create_session(self, *, user_email, surface, agent_id=None, **kwargs):
        from src.repositories import chat_session_repo

        return chat_session_repo().create_session(
            user_email=user_email,
            surface=surface,
            agent_id=agent_id,
        )


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_EVERYONE_GROUP, get_system_db
    from src.repositories import agents_repo, resource_grants_repo, user_group_members_repo, user_groups_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    conn.close()

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    user_group_members_repo().add_member("owner1", everyone["id"], source="system_seed")
    user_group_members_repo().add_member("other1", everyone["id"], source="system_seed")
    resource_grants_repo().create(everyone["id"], "chat", "chat")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Support Bot", slug="support-bot")
    other_agent_id = str(uuid.uuid4())
    agents_repo().create(id=other_agent_id, owner_user_id="owner1", name="Other Agent", slug="other-agent")

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner_token": create_access_token("owner1", "owner@test.com"),
        "other_token": create_access_token("other1", "other@test.com"),
        "agent_id": agent_id,
        "other_agent_id": other_agent_id,
    }


def _mint_agent_pat(owner_email: str, owner_id: str, agent_id: str, token_id: str) -> str:
    return create_access_token(
        user_id=owner_id,
        email=owner_email,
        token_id=token_id,
        typ="agent_pat",
        extra_claims={"agent_id": agent_id},
    )


def _register_agent_pat_row(owner_id: str, agent_id: str, token: str, token_id: str) -> None:
    from src.repositories import access_token_repo

    token_hash = hashlib.sha256(token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id,
        user_id=owner_id,
        name="agent-pat",
        token_hash=token_hash,
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )


def _create_session(env, monkeypatch, slug="support-bot", token=None) -> str:
    from app.api import agent_sessions

    manager = FakeManager()
    monkeypatch.setattr(agent_sessions, "get_current_chat_manager", lambda: manager)
    r = env["client"].post(
        f"/api/v1/agents/{slug}/sessions",
        json={},
        headers=_auth(token or env["owner_token"]),
    )
    assert r.status_code == 201, r.text
    return r.json()["session_id"]


def _seed_artifact(session_id: str, agent_id: str, **overrides) -> str:
    from src.repositories import agent_artifacts_repo

    artifact_id = overrides.pop("id", str(uuid.uuid4()))
    kwargs = {
        "id": artifact_id,
        "session_id": session_id,
        "agent_id": agent_id,
        "owner_user_id": "owner1",
        "filename": "report.csv",
        "object_key": f"agent-artifacts/{session_id}/report.csv",
        "size_bytes": 12,
        "content_type": "text/csv",
        "md5": "deadbeef",
    }
    kwargs.update(overrides)
    agent_artifacts_repo().create(**kwargs)
    return artifact_id


def test_list_artifacts_owner(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    artifact_id = _seed_artifact(session_id, env["agent_id"])

    r = env["client"].get(f"/api/v1/sessions/{session_id}/artifacts", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["has_more"] is False
    assert body["next_cursor"] is None
    assert len(body["data"]) == 1
    row = body["data"][0]
    assert row["id"] == artifact_id
    assert row["filename"] == "report.csv"
    assert row["size_bytes"] == 12
    assert row["content_type"] == "text/csv"
    assert row["created_at"]


def test_list_artifacts_pages_and_never_returns_an_unbounded_page(env, monkeypatch):
    """Devin review, "Artifact listing lacks a total bound": a session harvests
    on every turn, so its row count has no ceiling — the listing must page.
    Walking the cursor visits every row exactly once, in order, and no page
    exceeds the requested limit."""
    session_id = _create_session(env, monkeypatch)
    seeded = [_seed_artifact(session_id, env["agent_id"], filename=f"f{i:02d}.csv") for i in range(7)]

    seen: list[str] = []
    cursor = None
    pages = 0
    while True:
        params = {"limit": 3}
        if cursor is not None:
            params["cursor"] = cursor
        r = env["client"].get(
            f"/api/v1/sessions/{session_id}/artifacts", params=params, headers=_auth(env["owner_token"])
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert len(body["data"]) <= 3
        seen.extend(row["id"] for row in body["data"])
        pages += 1
        assert pages <= 10, "the cursor never terminated"
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        assert body["next_cursor"]
        cursor = body["next_cursor"]

    assert len(seen) == len(seeded) == 7
    assert len(set(seen)) == 7, "a row was returned on two pages"
    assert set(seen) == set(seeded)


def test_list_artifacts_rejects_a_limit_above_the_cap(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"limit": 5000}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 422


def test_list_artifacts_rejects_an_undecodable_cursor(env, monkeypatch):
    """A cursor that cannot be decoded is `400 invalid_cursor` — never a silent
    restart from the first page, which would loop a polling client forever."""
    session_id = _create_session(env, monkeypatch)
    _seed_artifact(session_id, env["agent_id"])

    for bad in ("!!!not-base64!!!", "bm8tc3VjaC1yb3c", "MjAyNi0wMS0wMVQwMDowMDowMA"):  # garbage, no key halves
        r = env["client"].get(
            f"/api/v1/sessions/{session_id}/artifacts", params={"cursor": bad}, headers=_auth(env["owner_token"])
        )
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["code"] == "invalid_cursor"


def test_list_artifacts_rejects_a_cursor_for_a_row_this_session_does_not_have(env, monkeypatch):
    """Devin review rounds 6 and 7: a syntactically valid cursor naming a key
    this session never issued used to page from that made-up position. It is a
    cursor we handed out or it is `invalid_cursor` — including one that names
    ANOTHER session's row, one whose row has since been deleted, and one whose
    id is real but whose TIMESTAMP was edited (the timestamp is what the
    keyset actually pages from)."""
    from app.api.agent_sessions import _artifact_cursor_encode

    session_id = _create_session(env, monkeypatch)
    other_session = _create_session(env, monkeypatch)
    mine = _seed_artifact(session_id, env["agent_id"], filename="mine.csv")
    theirs = _seed_artifact(other_session, env["agent_id"], filename="theirs.csv")

    from src.repositories import agent_artifacts_repo

    rows = {r["id"]: r for r in agent_artifacts_repo().list_for_session(session_id)}
    good = _artifact_cursor_encode(rows[mine])
    ok = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"cursor": good}, headers=_auth(env["owner_token"])
    )
    assert ok.status_code == 200, ok.text

    other_rows = {r["id"]: r for r in agent_artifacts_repo().list_for_session(other_session)}
    cross = _artifact_cursor_encode(other_rows[theirs])
    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"cursor": cross}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["code"] == "invalid_cursor"

    tampered = _artifact_cursor_encode({"created_at": rows[mine]["created_at"] - timedelta(hours=1), "id": mine})
    r_t = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"cursor": tampered}, headers=_auth(env["owner_token"])
    )
    assert r_t.status_code == 400, r_t.text
    assert r_t.json()["detail"]["code"] == "invalid_cursor"

    invented = _artifact_cursor_encode({"created_at": rows[mine]["created_at"], "id": "no-such-row"})
    r2 = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"cursor": invented}, headers=_auth(env["owner_token"])
    )
    assert r2.status_code == 400
    assert r2.json()["detail"]["code"] == "invalid_cursor"


def test_list_artifacts_does_not_read_the_whole_session_to_serve_one_page(env, monkeypatch):
    """Devin review round 4: the route used to load every row through
    `list_for_session` and slice it, so a one-row page cost the session's whole
    history. Paging is pushed into the repository query now — this pins the
    call shape so a future refactor cannot quietly go back to slicing."""
    from src.repositories import agent_artifacts_repo

    session_id = _create_session(env, monkeypatch)
    for i in range(4):
        _seed_artifact(session_id, env["agent_id"], filename=f"f{i}.csv")

    real = agent_artifacts_repo()
    calls: list[dict] = []

    class _RecordingRepo:
        def page_for_session(self, sid, *, limit, after=None):
            calls.append({"session_id": sid, "limit": limit, "after": after})
            return real.page_for_session(sid, limit=limit, after=after)

        def get(self, artifact_id):
            # The cursor-validation lookup (round 6) — one row, not the
            # session's history.
            return real.get(artifact_id)

        def list_for_session(self, sid):  # pragma: no cover - must not be called
            raise AssertionError("the paged listing must not read the whole session")

    from app.api import agent_sessions

    monkeypatch.setattr(agent_sessions, "agent_artifacts_repo", lambda: _RecordingRepo())

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts", params={"limit": 2}, headers=_auth(env["owner_token"])
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["data"]) == 2 and body["has_more"] is True

    r2 = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts",
        params={"limit": 2, "cursor": body["next_cursor"]},
        headers=_auth(env["owner_token"]),
    )
    assert r2.status_code == 200, r2.text

    assert len(calls) == 2, "one repository call per request, no extra reads"
    assert calls[0] == {"session_id": session_id, "limit": 2, "after": None}
    assert calls[1]["limit"] == 2
    assert calls[1]["after"] is not None, "the second page must resume from the keyset, not from an offset"


def test_list_artifacts_cross_owner_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    _seed_artifact(session_id, env["agent_id"])

    r = env["client"].get(f"/api/v1/sessions/{session_id}/artifacts", headers=_auth(env["other_token"]))
    assert r.status_code == 404


def test_download_artifact_streams_bytes(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/report.csv"
    store.put_bytes(key, b"a,b,c\n1,2,3\n", "deadbeef")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)

    artifact_id = _seed_artifact(session_id, env["agent_id"], object_key=key)

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.content == b"a,b,c\n1,2,3\n"
    assert r.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="report.csv"' in r.headers["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"


def test_download_artifact_gets_the_full_shared_header_set(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/page.html"
    store.put_bytes(key, b"<script>alert(1)</script>", "deadbeef")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)

    artifact_id = _seed_artifact(
        session_id, env["agent_id"], object_key=key, filename="page.html", content_type="text/html"
    )

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, no-store"
    assert 'attachment; filename="page.html"' in r.headers["content-disposition"]


class _StreamingFakeStore:
    """Object store that serves a download the way S3 does: lazily, in chunks,
    with `open_stream`. `before_first_chunk` (if set) is waited on inside the
    FIRST chunk read — the blocking network call, staged."""

    def __init__(self, blobs: dict[str, bytes], *, chunk_size: int = 4, before_first_chunk=None):
        self.blobs = blobs
        self.chunk_size = chunk_size
        self.before_first_chunk = before_first_chunk
        self.chunks_served = 0
        self.get_bytes_calls = 0
        self.closed = 0

    def get_bytes(self, key: str):
        self.get_bytes_calls += 1
        # Gated too, so a test that stages a slow transfer stages it for the
        # whole-object read as well — otherwise it would only prove the point
        # against the streaming path.
        if self.before_first_chunk is not None:
            assert self.before_first_chunk.wait(10), "the gated download was never released"
        return self.blobs.get(key)

    def open_stream(self, key: str, *, chunk_size: int | None = None):
        data = self.blobs.get(key)
        if data is None:
            return None
        size = chunk_size or self.chunk_size
        store = self

        def _chunks():
            try:
                first = True
                for start in range(0, len(data), size):
                    if first and store.before_first_chunk is not None:
                        assert store.before_first_chunk.wait(10), "the gated download was never released"
                    first = False
                    store.chunks_served += 1
                    yield data[start : start + size]
            finally:
                store.closed += 1

        return _chunks()


def test_download_artifact_streams_in_chunks_without_buffering_the_object(env, monkeypatch):
    """Devin review round 5: the download used to call the store's blocking
    `get_bytes` inline, holding the whole object in memory per request. It now
    pulls the store's own lazy reader, so memory is one chunk at a time and
    the whole-object read is never used when the store can stream."""
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    payload = b"0123456789abcdefghij"
    key = f"agent-artifacts/{session_id}/report.csv"
    store = _StreamingFakeStore({key: payload}, chunk_size=4)
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)
    artifact_id = _seed_artifact(session_id, env["agent_id"], object_key=key)

    r = env["client"].get(f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 200
    assert r.content == payload
    assert store.chunks_served == 5, "the object was not read in chunks"
    assert store.get_bytes_calls == 0, "the whole object was buffered despite a streaming store"
    assert store.closed == 1, "the underlying response was never closed"


def test_a_missing_object_is_still_a_clean_404_on_the_streaming_path(env, monkeypatch):
    """The stream is opened before the response starts, so a row whose blob is
    gone is a 404 rather than an empty 200."""
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = _StreamingFakeStore({})
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)
    artifact_id = _seed_artifact(session_id, env["agent_id"], object_key="agent-artifacts/gone.csv")

    r = env["client"].get(f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}", headers=_auth(env["owner_token"]))
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "artifact_not_found"


def test_a_slow_download_leaves_the_event_loop_free(env, monkeypatch):
    """The store's reads are blocking network calls. Run inline they stall the
    event loop for the whole transfer, so every other request on that loop
    waits behind one download.

    Driven on ONE event loop on purpose: `TestClient` gives each request its
    own portal (and therefore its own loop), so it cannot observe loop
    blocking at all — the route is awaited directly instead, with a plain
    ticker task as the thing that must keep running while the download is
    parked inside its first (gated) chunk read.
    """
    import threading
    from types import SimpleNamespace

    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    key = f"agent-artifacts/{session_id}/big.csv"
    release = threading.Event()
    store = _StreamingFakeStore({key: b"x" * 64}, chunk_size=8, before_first_chunk=release)
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)
    artifact_id = _seed_artifact(session_id, env["agent_id"], object_key=key)

    principal = SimpleNamespace(session=SimpleNamespace(id=session_id))

    async def _run():
        ticks = 0

        async def _ticker():
            nonlocal ticks
            while True:
                await asyncio.sleep(0.005)
                ticks += 1

        ticker = asyncio.create_task(_ticker())
        response = await agent_sessions.download_session_artifact(
            artifact_id,
            False,
            principal,  # type: ignore[arg-type]
        )

        async def _collect() -> bytes:
            return b"".join([chunk async for chunk in response.body_iterator])

        consumer = asyncio.create_task(_collect())
        # Let the body reach its first (gated) chunk read and sit there.
        before = ticks
        await asyncio.sleep(0.1)
        parked_ticks = ticks - before
        assert not consumer.done(), "the body finished before it could be observed parked"
        assert parked_ticks > 0, "the event loop was blocked by the download's object-store read"

        release.set()
        body = await consumer
        ticker.cancel()
        return body, parked_ticks

    body, parked_ticks = asyncio.run(_run())
    assert body == b"x" * 64
    assert parked_ticks >= 1


def test_download_artifact_sanitizes_filename_in_header(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/evil"
    store.put_bytes(key, b"data", "abc")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)

    artifact_id = _seed_artifact(
        session_id,
        env["agent_id"],
        filename="../evil",
        object_key=key,
        content_type="text/plain",
    )

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    assert 'filename="evil"' in r.headers["content-disposition"]
    assert ".." not in r.headers["content-disposition"]


def test_download_artifact_quote_in_filename_produces_well_formed_header(env, monkeypatch):
    """A stored filename containing `"` (e.g. from a pre-fix row, or any
    path that bypassed sanitize_filename before storage) must not produce
    a malformed `filename="a".txt"` Content-Disposition header — the quote
    is stripped so the header's quoted string stays well-formed."""
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/quoted"
    store.put_bytes(key, b"data", "abc")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)

    artifact_id = _seed_artifact(
        session_id,
        env["agent_id"],
        filename='a".txt',
        object_key=key,
        content_type="text/plain",
    )

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    header = r.headers["content-disposition"]
    # Well-formed: exactly two quote characters, the opening/closing pair
    # around the filename value — a quote embedded in the filename itself
    # would otherwise close the value early and leave a dangling `.txt"`.
    assert header.count('"') == 2
    assert header == 'attachment; filename="a.txt"'


def test_download_artifact_with_non_latin1_filename_gets_an_ascii_header(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/zprava"
    store.put_bytes(key, b"data", "abc")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)

    artifact_id = _seed_artifact(
        session_id,
        env["agent_id"],
        filename="Zpráva čtvrtletí 报告.docx",
        object_key=key,
        content_type="text/plain",
    )

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 200
    header = r.headers["content-disposition"]
    assert header.startswith("attachment; filename*=utf-8''")
    assert header.isascii()


def test_download_unknown_artifact_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/does-not-exist",
        headers=_auth(env["owner_token"]),
    )
    assert r.status_code == 404


def test_download_cross_agent_pat_returns_404(env, monkeypatch):
    session_id = _create_session(env, monkeypatch)
    artifact_id = _seed_artifact(session_id, env["agent_id"])

    token_id = str(uuid.uuid4())
    token = _mint_agent_pat("owner@test.com", "owner1", env["other_agent_id"], token_id)
    _register_agent_pat_row("owner1", env["other_agent_id"], token, token_id)

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(token),
    )
    assert r.status_code == 404


def test_download_matching_agent_pat_succeeds(env, monkeypatch):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/report.csv"
    store.put_bytes(key, b"data", "abc")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)
    artifact_id = _seed_artifact(session_id, env["agent_id"], object_key=key)

    token_id = str(uuid.uuid4())
    token = _mint_agent_pat("owner@test.com", "owner1", env["agent_id"], token_id)
    _register_agent_pat_row("owner1", env["agent_id"], token, token_id)

    r = env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(token),
    )
    assert r.status_code == 200
    assert r.content == b"data"


def _download(env, monkeypatch, *, filename, content_type, body=b"x"):
    from app.api import agent_sessions

    session_id = _create_session(env, monkeypatch)
    store = FakeObjectStore()
    key = f"agent-artifacts/{session_id}/stored"
    store.put_bytes(key, body, "deadbeef")
    monkeypatch.setattr(agent_sessions, "object_store", lambda: store)
    artifact_id = _seed_artifact(
        session_id, env["agent_id"], filename=filename, object_key=key, content_type=content_type
    )
    return env["client"].get(
        f"/api/v1/sessions/{session_id}/artifacts/{artifact_id}",
        headers=_auth(env["owner_token"]),
    )


def test_download_artifact_with_a_non_latin1_filename_keeps_the_real_name(env, monkeypatch):
    r = _download(env, monkeypatch, filename="přehled-Q3.csv", content_type="text/csv")

    assert r.status_code == 200
    disposition = r.headers["content-disposition"]
    assert disposition == "attachment; filename*=utf-8''p%C5%99ehled-Q3.csv"
    assert disposition.isascii()


def test_download_artifact_never_serves_active_content_as_renderable(env, monkeypatch):
    r = _download(env, monkeypatch, filename="page.html", content_type="text/html; charset=utf-8")

    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/octet-stream")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment")
