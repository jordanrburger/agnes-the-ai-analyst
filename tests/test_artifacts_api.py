"""Artifacts main-origin REST API — DuckDB-side, service faked.

``artifacts_repo()`` (and every table Artifacts touches) is
Postgres-only (A3 ratchet), so exercising `app/api/artifacts.py`'s
routing/gating logic against `seeded_app` (DuckDB-backed) needs the service
and the ``require_artifact_level`` gate swapped for in-memory fakes via
`app.dependency_overrides` — the exact mechanism the plan names ("the
service faked through app.api.artifacts._service dependency"). The real,
unfaked end-to-end path (real Postgres, real repos, real gating) is
`tests/db_pg/test_artifacts_api_pg.py`.

A small number of tests here intentionally do NOT override anything, to pin
the DuckDB fail-clean contract: `/api/admin/artifacts/usage` and
`/api/design-systems` still answer a typed `501 requires_postgres_backend`
on this backend.
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app.api import artifact_comments, artifacts
from app.artifacts.access import get_current_user, human_id
from app.instance_config import artifacts_config as _real_artifacts_config
from tests.artifacts.fakes import FakeObjectStore

_LEVEL_ORDER = ("read", "contribute", "manage", "owner", "admin")


class _FakeConn:
    """Stand-in for the SQLAlchemy `Connection` the service passes around.

    Every fake repo method below ignores it (state lives on the repo
    instance itself) — it only needs to exist so `with repo.engine.begin()
    as conn:` has something to bind `conn` to.
    """


class _FakeEngine:
    def begin(self):
        return _FakeTxn()

    def connect(self):
        return _FakeTxn()


class _FakeTxn:
    def __enter__(self) -> _FakeConn:
        return _FakeConn()

    def __exit__(self, *exc: object) -> bool:
        return False


def _now():
    return datetime.now(UTC)


class FakeArtifactsRepo:
    """In-memory stand-in for `ArtifactsPgRepository` — same method
    surface `ArtifactsService` calls, no SQL anywhere."""

    def __init__(self) -> None:
        self.engine = _FakeEngine()
        self._pubs: dict[str, dict] = {}
        self._versions: dict[tuple[str, int], dict] = {}
        self._counters: dict[tuple[str, str, str], int] = {}
        self._grants: dict[tuple[str, str], str] = {}
        self._user_grants: dict[tuple[str, str], dict] = {}
        self._next_id = 0

    def has_stale_index(self) -> bool:
        return False

    def _new_id(self, prefix: str) -> str:
        self._next_id += 1
        return f"{prefix}{self._next_id}"

    # -- the artifact row --------------------------------------------
    def create(
        self,
        *,
        owner_user_id,
        title,
        visibility,
        instance_audience,
        reader_menu,
        reader_menu_hidden=None,
        comments_open=True,
        comments_visible=True,
        created_by_agent_id=None,
        created_by_context=None,
        design_system_ref=None,
        content_system_ref=None,
        writing_style_ref=None,
        origin="person",
        content_kind="document",
    ) -> dict:
        pub_id = self._new_id("pub_")
        row = {
            "id": pub_id,
            "share_id": pub_id,
            "owner_user_id": owner_user_id,
            "created_by_agent_id": created_by_agent_id,
            "created_by_context": created_by_context,
            "origin": origin,
            "content_kind": content_kind,
            "title": title or "Untitled",
            "visibility": visibility,
            "instance_audience": instance_audience,
            "password_hash": None,
            "password_epoch": 0,
            "status": "draft",
            "trashed_at": None,
            "expires_at": None,
            "presentation": "available",
            "chat_enabled": False,
            "chat_agent_id": None,
            "head_mode": "latest",
            "head_version": None,
            "next_version": 1,
            "comments_open": comments_open,
            "comments_visible": comments_visible,
            "form_responses": False,
            "reader_menu": reader_menu,
            "reader_menu_hidden": list(reader_menu_hidden or []),
            "design_system_ref": design_system_ref,
            "content_system_ref": content_system_ref,
            "writing_style_ref": writing_style_ref,
            "created_at": _now(),
            "updated_at": _now(),
        }
        self._pubs[pub_id] = row
        return dict(row)

    def get(self, artifact_id: str) -> dict | None:
        row = self._pubs.get(artifact_id)
        return dict(row) if row else None

    def get_by_share_id(self, share_id: str) -> dict | None:
        for row in self._pubs.values():
            if row.get("share_id") == share_id:
                return dict(row)
        return None

    def list_for_user(self, user_id, *, group_ids, status=None, q=None, limit=50) -> list[dict]:
        out = []
        for row in self._pubs.values():
            visible = row["owner_user_id"] == user_id or (
                row["visibility"] == "instance" and row["instance_audience"] == "everyone"
            )
            if not visible:
                continue
            if status and row["status"] != status:
                continue
            if q and q.lower() not in row["title"].lower():
                continue
            out.append(dict(row))
        out.sort(key=lambda r: r["updated_at"], reverse=True)
        return out[:limit]

    def list_view(self, user_id, *, group_ids, view="all", limit=50, offset=0, **filters) -> tuple[list[dict], int]:
        """The list page's query, reduced to what the routing tests need:
        the ``mine``/``all`` split and the status/title filters of
        :meth:`list_for_user`. The real query is covered end to end in
        ``tests/db_pg/test_artifact_user_tags_pg.py``."""
        rows = self.list_for_user(
            user_id, group_ids=group_ids, status=filters.get("status"), q=filters.get("q"), limit=1000
        )
        if view == "mine":
            rows = [r for r in rows if r["owner_user_id"] == user_id]
        elif view == "shared":
            rows = [r for r in rows if r["owner_user_id"] != user_id]
        owner = filters.get("owner")
        if owner:
            rows = [r for r in rows if r["owner_user_id"] == owner]
        decorated = [
            {
                "owner_name": None,
                "owner_email": None,
                "via_group_ids": [] if r["owner_user_id"] == user_id else ["everyone"],
                "open_comments": 0,
                "opens_total": None,
                "opens_unique": None,
                "my_tags": [],
                **self._head_summary(r),
                **r,
            }
            for r in rows
        ]
        return decorated[offset : offset + limit], len(decorated)

    def get_in(self, conn, artifact_id: str, *, for_update: bool = False, include_import: bool = False) -> dict | None:
        """:meth:`get`, in the caller's (fake) transaction — no real locking,
        an in-memory stand-in has nothing else to race with."""
        return self.get(artifact_id)

    def list_view_owners(self, user_id, *, group_ids, view="all", limit=500, **filters) -> tuple[list[dict], bool]:
        """The owner typeahead's scoped owner set: the owners of what
        :meth:`list_view` would show, ignoring ``q``/``owner``/paging (the
        caller never passes them)."""
        rows, _ = self.list_view(user_id, group_ids=group_ids, view=view, limit=1000, **filters, include_everyone=True)
        seen: dict[str, dict] = {}
        for r in rows:
            seen.setdefault(
                r["owner_user_id"],
                {"owner_user_id": r["owner_user_id"], "owner_name": r["owner_name"], "owner_email": r["owner_email"]},
            )
        owners = list(seen.values())
        return owners[:limit], len(owners) > limit

    def update_settings(self, artifact_id: str, **fields) -> dict:
        row = self._pubs[artifact_id]
        row.update(fields)
        row["updated_at"] = _now()
        return dict(row)

    def update_settings_in(self, conn, artifact_id: str, **fields) -> None:
        if fields:
            self._pubs[artifact_id].update(fields)
            self._pubs[artifact_id]["updated_at"] = _now()

    def stamp_edited(self, conn, artifact_id: str) -> None:
        return None

    def bump_share_generation(self, conn, artifact_id: str) -> int:
        row = self._pubs[artifact_id]
        row["share_generation"] = int(row.get("share_generation") or 0) + 1
        return row["share_generation"]

    def rotate_share_id(self, artifact_id: str) -> str:
        new_id = self._new_id("shr_")
        row = self._pubs[artifact_id]
        row["share_id"] = new_id
        row["share_generation"] = int(row.get("share_generation") or 0) + 1
        row["password_epoch"] = int(row.get("password_epoch") or 0) + 1
        return new_id

    def delete_in(self, conn, artifact_id: str) -> list[str]:
        keys = [
            k
            for (pid, _n), v in self._versions.items()
            if pid == artifact_id
            for k in (v.get("html_key"), v.get("source_key"))
            if k
        ]
        self._versions = {k: v for k, v in self._versions.items() if k[0] != artifact_id}
        self._pubs.pop(artifact_id, None)
        return keys

    # -- versions ---------------------------------------------------------
    def allocate_version_number(self, conn, artifact_id: str) -> int:
        row = self._pubs[artifact_id]
        n = row["next_version"]
        row["next_version"] += 1
        return n

    def newest_version_number(self, conn, artifact_id: str, *, states=("live",)) -> int | None:
        numbers = [n for (pid, n), v in self._versions.items() if pid == artifact_id and v.get("state") in states]
        return max(numbers) if numbers else None

    def reserve_version(
        self,
        conn,
        artifact_id,
        number,
        *,
        author_user_id,
        author_agent_id,
        title,
        note,
        base_version,
        source_type,
        html_key,
        source_key,
        design_system_ref,
        queries_key=None,
        queries_hash=None,
        summary=None,
        keywords=None,
        design_system_ref_state=None,
        content_system_ref=None,
        content_system_digest=None,
        writing_style_ref=None,
        writing_style_digest=None,
        publish_token=None,
        inherit_keywords=False,
        properties=None,
        workbook_key=None,
    ) -> None:
        if inherit_keywords and keywords is None:
            head = self._versions.get((artifact_id, self._pubs[artifact_id].get("head_version")))
            keywords = list(head.get("keywords") or []) if head else None
        self._versions[(artifact_id, number)] = {
            "summary": summary,
            "keywords": keywords,
            "properties": properties or {},
            "summary_source": "author" if summary else None,
            "artifact_id": artifact_id,
            "number": number,
            "state": "reserved",
            "author_user_id": author_user_id,
            "author_agent_id": author_agent_id,
            "queries_key": queries_key,
            "queries_hash": queries_hash,
            "title": title,
            "note": note,
            "base_version": base_version,
            "source_type": source_type,
            "html_key": html_key,
            "source_key": source_key,
            "workbook_key": workbook_key,
            "html_bytes": 0,
            "source_bytes": 0,
            "html_sha256": None,
            "design_system_ref": design_system_ref,
            "design_system_ref_state": design_system_ref_state or ("resolved" if design_system_ref else None),
            "content_system_ref": content_system_ref,
            "content_system_digest": content_system_digest,
            "writing_style_ref": writing_style_ref,
            "writing_style_digest": writing_style_digest,
            "reserved_at": _now(),
            "finalized_at": None,
        }

    def finalize_version(
        self,
        conn,
        artifact_id,
        number,
        *,
        state,
        html_bytes,
        source_bytes,
        html_sha256,
        cover_key=None,
        cover_sha256=None,
        inherit_keywords=False,
        workbook_bytes=0,
    ) -> None:
        v = self._versions[(artifact_id, number)]
        v.update(
            state=state, html_bytes=html_bytes, source_bytes=source_bytes, html_sha256=html_sha256, finalized_at=_now()
        )

    def get_version(self, artifact_id: str, number: int) -> dict | None:
        v = self._versions.get((artifact_id, number))
        return dict(v) if v else None

    def _head_summary(self, pub: dict) -> dict:
        head = self._versions.get((pub["id"], pub.get("head_version"))) or {}
        return {
            "head_summary": head.get("summary"),
            "head_keywords": list(head.get("keywords") or []),
            "head_summary_source": head.get("summary_source"),
        }

    def set_version_summary(self, artifact_id: str, number: int, **fields) -> dict | None:
        v = self._versions.get((artifact_id, number))
        if v is None:
            return None
        if "summary" in fields:
            v["summary"] = fields["summary"]
            v["summary_source"] = (fields.get("summary_source") or "author") if fields["summary"] else None
        if "keywords" in fields:
            v["keywords"] = fields["keywords"]
        return dict(v)

    def list_versions(self, artifact_id: str, *, states=("live",)) -> list[dict]:
        return [dict(v) for (pid, _n), v in self._versions.items() if pid == artifact_id and v["state"] in states]

    def count_versions(self, artifact_id: str, *, states=("live",)) -> int:
        return len(self.list_versions(artifact_id, states=states))

    def delete_version(self, conn, artifact_id: str, number: int) -> dict:
        row = self._versions.pop((artifact_id, number), None)
        if row is None:
            raise KeyError(f"{artifact_id}@v{number}")
        return dict(row)

    def lock_design_system_version(self, conn, design_system_id: str, number: int) -> bool:
        return True

    def recompute_head(self, conn, artifact_id: str) -> int | None:
        pub = self._pubs[artifact_id]
        live = [v["number"] for (pid, _n), v in self._versions.items() if pid == artifact_id and v["state"] == "live"]
        if pub["head_mode"] == "pinned" and pub["head_version"] in live:
            head = pub["head_version"]
        else:
            head = max(live) if live else None
            if head is None:
                pub["head_mode"] = "latest"
        pub["head_version"] = head
        pub["design_system_ref"] = self._versions[(artifact_id, head)].get("design_system_ref") if head else None
        pub["content_system_ref"] = self._versions[(artifact_id, head)].get("content_system_ref") if head else None
        pub["writing_style_ref"] = self._versions[(artifact_id, head)].get("writing_style_ref") if head else None
        return head

    # -- quota counters -----------------------------------------------------
    def bump_counter(self, conn, scope: str, key: str, bucket: str) -> int:
        k = (scope, key, bucket)
        self._counters[k] = self._counters.get(k, 0) + 1
        return self._counters[k]

    # -- group grants (the contribute/manage level, spec §7) -------------
    def grants_for(self, artifact_id: str) -> list[dict]:
        return [
            {"artifact_id": pid, "group_id": gid, "level": level}
            for (pid, gid), level in self._grants.items()
            if pid == artifact_id
        ]

    def set_grant(self, artifact_id: str, group_id: str, level: str, *, assigned_by=None) -> None:
        self._grants[(artifact_id, group_id)] = level

    def remove_grant(self, artifact_id: str, group_id: str) -> None:
        self._grants.pop((artifact_id, group_id), None)

    # -- direct, per-user grants (migration 0167, Task 8's people panel) --
    def user_grants_for(self, artifact_id: str) -> list[dict]:
        return [
            {"user_id": uid, "email": v["email"], "name": v["name"], "level": v["level"]}
            for (pid, uid), v in self._user_grants.items()
            if pid == artifact_id
        ]

    def set_user_grant(self, artifact_id: str, user_id: str, email: str, name: str | None, level: str) -> None:
        """Test-only seeding helper — the fake has no `users` table to join."""
        self._user_grants[(artifact_id, user_id)] = {"email": email, "name": name, "level": level}

    # -- blob-deletion outbox -------------------------------------------
    def enqueue_blob_deletions(self, conn, artifact_id, keys) -> None:
        pass  # nothing in these tests reads the outbox back


class FakeCommentsRepo:
    def __init__(self) -> None:
        self.engine = _FakeEngine()
        self._threads: dict[str, dict] = {}
        self._next_id = 0

    def _new_id(self, prefix: str) -> str:
        self._next_id += 1
        return f"{prefix}{self._next_id}"

    def create_thread(
        self,
        *,
        artifact_id,
        version_number,
        selector,
        body,
        title=None,
        author_user_id=None,
        mention_user_ids=(),
        origin="comment",
        events=None,
        in_transaction=None,
        page_id=None,
        before_insert=None,
        link_assets=None,
        with_thread=None,
    ) -> dict:
        thread_id = self._new_id("pct_")
        row = {
            "id": thread_id,
            "artifact_id": artifact_id,
            "page_id": page_id,
            "version_number": version_number,
            "selector": selector,
            "kind": "passage" if selector else "document",
            "origin": origin,
            "title": title,
            "body": body,
            "author_user_id": author_user_id,
            "status": "open",
            "addressed_in_version": None,
            "status_note": None,
            "status_by": None,
            "status_at": None,
            "created_at": _now(),
            "replies": [],
            "mentions": [{"id": self._new_id("pcm_"), "user_id": u} for u in mention_user_ids],
        }
        self._threads[thread_id] = row
        return dict(row)

    def get_thread(self, thread_id: str) -> dict | None:
        row = self._threads.get(thread_id)
        return dict(row) if row else None

    def list_threads(
        self,
        artifact_id: str,
        *,
        version_number=None,
        status=None,
        kind=None,
        author_user_id=None,
        origin=None,
        page_id=None,
        exclude_page_ids=(),
    ) -> list[dict]:
        return [
            dict(t)
            for t in self._threads.values()
            if t["artifact_id"] == artifact_id
            and (version_number is None or t["version_number"] == version_number)
            and (status is None or t["status"] == status)
            and (kind is None or t["kind"] == kind)
            and (origin is None or t["origin"] == origin)
            and (author_user_id is None or t["author_user_id"] == author_user_id)
            and (page_id is None or t["page_id"] == page_id)
            and t["page_id"] not in exclude_page_ids
        ]

    def counts(self, artifact_id: str, *, author_user_id=None, page_id=None, exclude_page_ids=()) -> dict:
        out = {"open": 0, "addressed": 0, "dismissed": 0}
        threads = self.list_threads(
            artifact_id, author_user_id=author_user_id, page_id=page_id, exclude_page_ids=exclude_page_ids
        )
        for t in threads:
            out[t["status"]] += 1
        return out

    def set_status(
        self,
        thread_id,
        *,
        status,
        addressed_in_version=None,
        status_note=None,
        by=None,
        expected_status=None,
        events=None,
        before_update=None,
    ):
        row = self._threads[thread_id]
        if expected_status is not None and row["status"] != expected_status:
            return None
        row.update(
            status=status,
            addressed_in_version=addressed_in_version if status == "addressed" else None,
            status_note=None if status == "open" else status_note,
            status_by=None if status == "open" else by,
            status_at=None if status == "open" else _now(),
        )
        return dict(row)

    def delete_thread(self, thread_id: str, *, events=None, before_delete=None) -> bool:
        return self._threads.pop(thread_id, None) is not None

    def count_threads_referencing(
        self, artifact_id: str, version_number: int, *, open_only=True, conn=None, page_id=None
    ) -> int:
        return sum(
            1
            for t in self._threads.values()
            if t["artifact_id"] == artifact_id
            and t["version_number"] == version_number
            and t["selector"]
            and (not open_only or t["status"] == "open")
        )

    def add_reply(
        self,
        thread_id: str,
        *,
        body,
        author_user_id=None,
        mention_user_ids=(),
        events=None,
        in_transaction=None,
        link_assets=None,
    ) -> dict:
        reply = {
            "id": self._new_id("pcr_"),
            "thread_id": thread_id,
            "body": body,
            "author_user_id": author_user_id,
            "created_at": _now(),
            "mentions": [{"id": self._new_id("pcm_"), "user_id": u} for u in mention_user_ids],
        }
        self._threads[thread_id].setdefault("replies", []).append(reply)
        return dict(reply)

    def thread_bytes(self, thread_id: str) -> int:
        t = self._threads[thread_id]
        total = len(t["body"].encode("utf-8"))
        total += sum(len(r["body"].encode("utf-8")) for r in t.get("replies", []))
        return total


def _fake_require_level(fake_repo: FakeArtifactsRepo, required: str):
    """Replacement for `require_artifact_level(required)` bound to the
    fake repo — 404 (never 403) when the row is invisible, matching the real
    dependency's contract, but computed from in-memory state instead of
    `artifact_grants`/`resource_grants` (both out of reach on DuckDB)."""

    from fastapi import Depends, Path

    def _dep_impl(
        request: Request, artifact_id: str = Path(), user: dict = Depends(get_current_user)
    ) -> tuple[dict, dict, str]:
        pub = fake_repo.get(artifact_id)
        level = None
        if pub is not None:
            if pub["owner_user_id"] == human_id(user):
                level = "owner"
            elif pub["visibility"] == "instance" and pub["instance_audience"] == "everyone":
                level = "read"
        if pub is None or level is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
        if _LEVEL_ORDER.index(level) < _LEVEL_ORDER.index(required):
            raise HTTPException(status_code=403, detail={"error": "insufficient_level", "required": required})
        return user, pub, level

    return _dep_impl


@pytest.fixture
def fake_repo() -> FakeArtifactsRepo:
    return FakeArtifactsRepo()


@pytest.fixture
def fake_comments_repo() -> FakeCommentsRepo:
    return FakeCommentsRepo()


@pytest.fixture
def fake_config() -> dict:
    return {
        "enabled": True,
        "host": "hub.agnes.example.com",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }


@pytest.fixture
def fake_service(fake_repo, fake_comments_repo, fake_config):
    from app.instance_config import artifacts_limits
    from src.artifacts.service import ArtifactsService

    return ArtifactsService(
        repo=fake_repo,
        comments_repo=fake_comments_repo,
        store=FakeObjectStore(),
        limits=artifacts_limits(),
        config=fake_config,
    )


@pytest.fixture
def client(seeded_app, fake_service, fake_repo, fake_config, monkeypatch):
    app = seeded_app["client"].app

    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: fake_config)

    app.dependency_overrides[artifacts._service] = lambda: fake_service
    app.dependency_overrides[artifact_comments._service] = lambda: fake_service
    app.dependency_overrides[artifacts._require_read] = _fake_require_level(fake_repo, "read")
    app.dependency_overrides[artifacts._require_manage] = _fake_require_level(fake_repo, "manage")
    app.dependency_overrides[artifacts._require_owner] = _fake_require_level(fake_repo, "owner")
    app.dependency_overrides[artifact_comments._require_read] = _fake_require_level(fake_repo, "read")

    yield seeded_app["client"]

    app.dependency_overrides.pop(artifacts._service, None)
    app.dependency_overrides.pop(artifact_comments._service, None)
    app.dependency_overrides.pop(artifacts._require_read, None)
    app.dependency_overrides.pop(artifacts._require_manage, None)
    app.dependency_overrides.pop(artifacts._require_owner, None)
    app.dependency_overrides.pop(artifact_comments._require_read, None)


@pytest.fixture
def auth_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['analyst_token']}"}


@pytest.fixture
def other_user_headers(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['viewer_token']}"}


@pytest.fixture
def created_pub(client: TestClient, auth_headers) -> dict:
    r = client.post("/api/artifacts", json={"markdown": "# Private\n\ntext"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# the plan's three named cases
# ---------------------------------------------------------------------------
def test_create_refuses_a_data_setting_it_would_otherwise_drop(client: TestClient, fake_service, auth_headers):
    r = client.post(
        "/api/artifacts",
        json={"markdown": "# Q3", "data_settings": {"data_mode": "viewer", "refresh_min_intervals_s": 7200}},
        headers=auth_headers,
    )
    assert r.status_code == 422, r.text


def test_create_and_read_roundtrip(client: TestClient, fake_service, auth_headers):
    r = client.post("/api/artifacts", json={"markdown": "# Q3"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["head_version"] == 1 and body["url"].startswith("https://hub.")
    assert "password_hash" not in body and body["has_password"] is False
    r2 = client.get(f"/api/artifacts/{body['id']}", headers=auth_headers)
    assert r2.status_code == 200 and r2.json()["title"] == "Q3"


def test_page_context_describes_the_detail_page(client: TestClient, auth_headers, created_pub):
    r = client.get(f"/api/artifacts/{created_pub['id']}/page-context", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["level"] == "owner" and body["is_owner"] is True and body["threads_open"] == 0
    assert body["owner_label"] and body["reach"]["who"]["text"]
    assert body["can_edit_summary"] is True
    assert body["data_panel"]["settings"]["data_mode"] == "none"
    assert {c["seconds"] for c in body["data_panel"]["cadence_choices"]} >= {3600, 86400}


def test_page_context_lists_people_shared_directly(client: TestClient, auth_headers, created_pub, fake_repo):
    fake_repo.set_user_grant(created_pub["id"], "u-ana", "ana@x.io", "Ana", "contribute")
    body = client.get(f"/api/artifacts/{created_pub['id']}/page-context", headers=auth_headers).json()
    assert body["shared_people"] == [{"user_id": "u-ana", "name": "Ana", "level": "contribute"}]
    assert body["shared_people_count"] == 1


def test_reader_menu_hidden_create_and_patch_round_trip(client: TestClient, auth_headers):
    r = client.post(
        "/api/artifacts",
        json={"markdown": "# Q3", "reader_menu_hidden": ["markdown", "versions"]},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    # Canonical order (``READER_MENU_ITEMS`` order), not input order.
    assert r.json()["reader_menu_hidden"] == ["versions", "markdown"]
    artifact_id = r.json()["id"]

    r2 = client.patch(f"/api/artifacts/{artifact_id}", json={"reader_menu_hidden": ["chat"]}, headers=auth_headers)
    assert r2.status_code == 200, r2.text
    assert r2.json()["reader_menu_hidden"] == ["chat"]

    r3 = client.get(f"/api/artifacts/{artifact_id}", headers=auth_headers)
    assert r3.status_code == 200 and r3.json()["reader_menu_hidden"] == ["chat"]

    # Clearing back to the empty list (show everything) round-trips too.
    r4 = client.patch(f"/api/artifacts/{artifact_id}", json={"reader_menu_hidden": []}, headers=auth_headers)
    assert r4.status_code == 200, r4.text
    assert r4.json()["reader_menu_hidden"] == []


def test_reader_menu_hidden_unknown_item_is_422(client: TestClient, auth_headers, created_pub):
    r = client.patch(
        f"/api/artifacts/{created_pub['id']}", json={"reader_menu_hidden": ["bogus"]}, headers=auth_headers
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_reader_menu_item"


def test_chat_settings_round_trip_over_the_api(client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch):
    """Ask Agnes phase 2 (spec §5.2): ``PATCH`` accepts ``chat_enabled`` and
    ``chat_agent_id`` (explicit ``null`` clears the pin, like the reminder
    agent), and every artifact response carries ``chat_enabled`` plus the
    computed ``chat_available`` (switch AND opt-in) for its readers, and the
    pin (`chat_agent_id` / `chat_agent_name`) for its managers."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert created_pub["chat_enabled"] is False and created_pub["chat_available"] is False
    assert created_pub["chat_agent_id"] is None and created_pub["chat_agent_name"] is None

    fake_repo._pubs[created_pub["id"]]["chat_agent_id"] = "agt-1"
    r = client.patch(f"/api/artifacts/{created_pub['id']}", json={"chat_enabled": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["chat_enabled"] is True and r.json()["chat_available"] is True
    assert r.json()["chat_agent_id"] == "agt-1"  # untouched: the key was not sent

    r = client.patch(f"/api/artifacts/{created_pub['id']}", json={"chat_agent_id": None}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["chat_agent_id"] is None and r.json()["chat_agent_name"] is None
    assert fake_repo._pubs[created_pub["id"]]["chat_agent_id"] is None
    for body in (
        client.get(f"/api/artifacts/{created_pub['id']}", headers=auth_headers).json(),
        *client.get("/api/artifacts", headers=auth_headers).json()["data"],
    ):
        assert body["chat_enabled"] is True and body["chat_available"] is True


def test_chat_settings_are_refused_over_the_api_while_the_switch_is_off(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    r = client.patch(
        f"/api/artifacts/{created_pub['id']}", json={"title": "Renamed", "chat_enabled": True}, headers=auth_headers
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "artifact_chat_disabled"
    row = fake_repo._pubs[created_pub["id"]]
    assert row["chat_enabled"] is False and row["title"] != "Renamed"
    # Stored on, the switch still decides what is usable right now.
    row["chat_enabled"] = True
    body = client.get(f"/api/artifacts/{created_pub['id']}", headers=auth_headers).json()
    assert body["chat_enabled"] is True and body["chat_available"] is False


def test_detail_carries_the_viewer_context_only_when_asked(client: TestClient, auth_headers, created_pub, monkeypatch):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    plain = client.get(f"/api/artifacts/{created_pub['id']}", headers=auth_headers).json()
    assert "viewer" not in plain
    r = client.get(f"/api/artifacts/{created_pub['id']}?include=viewer", headers=auth_headers)
    assert r.status_code == 200, r.text
    viewer = r.json()["viewer"]
    assert viewer["level"] in {"owner", "admin"} and viewer["last_read"] is None


def test_viewer_context_says_how_the_caller_edits_it(client: TestClient, auth_headers, created_pub, monkeypatch):
    from app.artifacts.edit_entry import EditEntry

    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    url = f"/api/artifacts/{created_pub['id']}?include=viewer"
    assert client.get(url, headers=auth_headers).json()["viewer"]["edit"] is None
    entry = EditEntry(state="edit", route="agnes", reason="it has footnotes", agnes_url="/chat?q=edit")
    monkeypatch.setattr("app.artifacts.edit_entry.edit_entry", lambda app, user, pub, level: entry)
    assert client.get(url, headers=auth_headers).json()["viewer"]["edit"] == {
        "state": "edit",
        "route": "agnes",
        "reason": "it has footnotes",
        "agnes_url": "/chat?q=edit",
        "draft_saved_at": None,
    }

    def broken(app, user, pub, level):
        raise RuntimeError("store down")

    monkeypatch.setattr("app.artifacts.edit_entry.edit_entry", broken)
    r = client.get(url, headers=auth_headers)
    assert r.status_code == 200 and r.json()["viewer"]["edit"] is None


def test_a_reader_gets_no_manager_settings(client: TestClient, other_user_headers, created_pub, fake_repo, monkeypatch):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    fake_repo._pubs[created_pub["id"]].update(visibility="instance", instance_audience="everyone")
    r = client.get(f"/api/artifacts/{created_pub['id']}?include=settings", headers=other_user_headers)
    assert r.status_code == 200, r.text
    settings = r.json()["settings"]
    assert settings["backing_accounts"] == []
    assert settings["chat_agent_options"] == []
    assert settings["viewer_authors"] is None
    assert settings["other_service_accounts"] == 0
    assert not (settings["reach"].get("data") or {}).get("account_name")


def test_non_visible_artifact_is_404_not_403(client: TestClient, other_user_headers, created_pub):
    r = client.get(f"/api/artifacts/{created_pub['id']}", headers=other_user_headers)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_not_found"


def test_visibility_public_refused_when_external_access_denied(
    client: TestClient, auth_headers, created_pub, fake_config
):
    fake_config["external_access"] = "deny"
    r = client.put(
        f"/api/artifacts/{created_pub['id']}/visibility", json={"visibility": "public"}, headers=auth_headers
    )
    assert r.status_code == 403 and r.json()["detail"]["error"] == "external_access_denied"


def test_create_without_visibility_succeeds_under_deny_with_a_public_default(
    client: TestClient, auth_headers, fake_service, monkeypatch
):
    from app import instance_config as ic

    real = _real_artifacts_config
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *k, default=None: (
            {"enabled": True, "external_access": "deny", "default_visibility": "public"}
            if k == ("artifacts",)
            else default
        ),
    )
    resolved = real()
    assert resolved["default_visibility"] == "instance"
    monkeypatch.setattr(artifacts, "artifacts_config", lambda: resolved)
    fake_service.config = resolved
    r = client.post("/api/artifacts", json={"markdown": "# Hi"}, headers=auth_headers)
    assert r.status_code == 201, r.text
    assert r.json()["visibility"] == "instance"


def test_explicit_public_is_still_refused_under_deny(client: TestClient, auth_headers, fake_config):
    fake_config["external_access"] = "deny"
    r = client.post("/api/artifacts", json={"markdown": "# Hi", "visibility": "public"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "external_access_denied"


@pytest.mark.parametrize("external_access, expected", [("allow", True), ("deny", False)])
def test_list_rows_say_whether_public_links_exist(
    client: TestClient, auth_headers, created_pub, fake_config, monkeypatch, external_access, expected
):
    fake_config["external_access"] = external_access
    monkeypatch.setattr(artifacts, "artifacts_config", lambda: fake_config)
    rows = client.get("/api/artifacts", headers=auth_headers).json()["data"]
    row = next(r for r in rows if r["id"] == created_pub["id"])
    assert row["capabilities"]["public_links"] is expected


def test_password_on_a_signed_in_only_artifact_is_409(client: TestClient, auth_headers, created_pub):
    """Passwords protect public links only; `created_pub` is `instance`."""
    assert created_pub["visibility"] == "instance"
    r = client.put(f"/api/artifacts/{created_pub['id']}/password", json={"password": "hunter22"}, headers=auth_headers)
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["error"] == "password_requires_public_link"
    assert "Signed-in access is already controlled by sharing" in detail["message"]
    # Clearing is always allowed.
    assert client.delete(f"/api/artifacts/{created_pub['id']}/password", headers=auth_headers).status_code == 204


def test_password_on_a_public_artifact_sets_and_reports_active(
    client: TestClient, auth_headers, created_pub, fake_repo
):
    pid = created_pub["id"]
    fake_repo._pubs[pid]["visibility"] = "public"
    body = client.put(f"/api/artifacts/{pid}/password", json={"password": "hunter22"}, headers=auth_headers).json()
    assert body["has_password"] is True and body["password_active"] is True


def test_create_with_a_writing_style_and_the_kind_is_enforced_both_ways(client: TestClient, auth_headers, monkeypatch):
    from tests.content_systems.style_fixtures import install_fake_styles

    plain, _ = install_fake_styles(monkeypatch)
    ok = client.post("/api/artifacts", json={"markdown": "# Q3", "writing_style": plain}, headers=auth_headers)
    assert ok.status_code == 201, ok.text
    wrong_slot = client.post("/api/artifacts", json={"markdown": "# Q3", "content_system": plain}, headers=auth_headers)
    assert wrong_slot.status_code == 422
    assert wrong_slot.json()["detail"]["error"] == "content_system_invalid"
    assert "writing_style" in wrong_slot.json()["detail"]["hint"]
    wrong_kind = client.post(
        "/api/artifacts", json={"markdown": "# Q3", "writing_style": "agnes/data-report@1"}, headers=auth_headers
    )
    assert wrong_kind.status_code == 422
    assert wrong_kind.json()["detail"]["error"] == "writing_style_invalid"
    assert "content_system" in wrong_kind.json()["detail"]["hint"]


def test_create_from_the_report_starter_pins_the_content_system_and_explicit_choices_win(
    client: TestClient, auth_headers, monkeypatch
):
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "agnes/data-report@1" if keys[-1] == "recommended_content_system" else default,
    )
    started = client.post("/api/artifacts", json={"starter": "report"}, headers=auth_headers)
    assert started.status_code == 201, started.text
    assert started.json()["content_system_ref"] == "agnes/data-report@1"
    explicit = client.post(
        "/api/artifacts",
        json={"starter": "report", "content_system": "agnes/data-report@2", "markdown": "# Mine"},
        headers=auth_headers,
    )
    assert explicit.status_code == 201, explicit.text
    assert explicit.json()["content_system_ref"] == "agnes/data-report@2"


def test_a_version_omitting_the_writing_style_keeps_it_and_null_clears_it(
    client: TestClient, auth_headers, monkeypatch
):
    from tests.content_systems.style_fixtures import install_fake_styles

    plain, _ = install_fake_styles(monkeypatch)
    created = client.post("/api/artifacts", json={"markdown": "# Q3", "writing_style": plain}, headers=auth_headers)
    artifact_id = created.json()["id"]
    kept = client.post(
        f"/api/artifacts/{artifact_id}/versions", json={"markdown": "# Q4", "base_version": 1}, headers=auth_headers
    )
    assert kept.status_code == 201, kept.text
    assert kept.json()["writing_style_ref"] == plain
    cleared = client.post(
        f"/api/artifacts/{artifact_id}/versions",
        json={"markdown": "# Q5", "base_version": 2, "writing_style": None},
        headers=auth_headers,
    )
    assert cleared.status_code == 201, cleared.text
    assert cleared.json()["writing_style_ref"] is None


# ---------------------------------------------------------------------------
# additional coverage
# ---------------------------------------------------------------------------
def test_create_requires_exactly_one_of_html_or_markdown(client: TestClient, auth_headers):
    both = client.post("/api/artifacts", json={"html": "<p>x</p>", "markdown": "# x"}, headers=auth_headers)
    assert both.status_code == 400 and both.json()["detail"]["error"] == "invalid_content"
    neither = client.post("/api/artifacts", json={}, headers=auth_headers)
    assert neither.status_code == 400 and neither.json()["detail"]["error"] == "invalid_content"


def test_list_artifacts_mine(client: TestClient, auth_headers, created_pub):
    r = client.get("/api/artifacts", headers=auth_headers)
    assert r.status_code == 200
    ids = {p["id"] for p in r.json()["data"]}
    assert created_pub["id"] in ids


def test_list_artifacts_owner_query_param_is_forwarded(client: TestClient, auth_headers, created_pub, fake_repo):
    # `owner` reaches `list_view` as its own keyword, not folded into `q` —
    # a second artifact owned by someone else is excluded even though the
    # caller (owner of `created_pub`) could otherwise see it.
    other = fake_repo.create(
        owner_user_id="someone-else",
        title="Someone else's",
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
    )
    r = client.get("/api/artifacts", params={"owner": created_pub["owner_user_id"]}, headers=auth_headers)
    assert r.status_code == 200
    ids = {p["id"] for p in r.json()["data"]}
    assert ids == {created_pub["id"]}
    assert other["id"] not in ids


def test_submit_version_is_live(client: TestClient, auth_headers, created_pub):
    r = client.post(
        f"/api/artifacts/{created_pub['id']}/versions",
        json={"markdown": "# Q3 v2", "base_version": 1},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    v = r.json()
    assert v["number"] == 2 and v["state"] == "live"  # owner submit is live immediately


def test_publish_response_reports_a_pinned_head(client: TestClient, auth_headers, created_pub, fake_repo):
    url = f"/api/artifacts/{created_pub['id']}/versions"
    latest = client.post(url, json={"markdown": "# v2", "base_version": 1}, headers=auth_headers).json()
    assert latest["head_pinned"] is False and latest["head_version"] == 2
    fake_repo._pubs[created_pub["id"]].update(head_mode="pinned", head_version=1)
    pinned = client.post(url, json={"markdown": "# v3", "base_version": 2}, headers=auth_headers).json()
    assert pinned["number"] == 3 and pinned["head_pinned"] is True and pinned["head_version"] == 1


_SHEET_PAGE = (
    '<html><body><a href="https://docs.google.com/spreadsheets/d/'
    + "1" * 44
    + '/edit" data-agnes-embed>Budget</a></body></html>'
)
_VIDEO_PAGE = '<html><body><a href="https://youtu.be/dQw4w9WgXcQ" data-agnes-embed>Demo</a></body></html>'


def _embeds_switch(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "artifact_embeds" else real(name))


def test_publish_warns_when_a_google_embed_will_only_be_a_link(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    _embeds_switch(monkeypatch, True)
    url = f"/api/artifacts/{created_pub['id']}/versions"
    static = client.post(url, json={"html": _SHEET_PAGE, "base_version": 1}, headers=auth_headers)
    assert static.status_code == 201, static.text
    assert static.json()["notices"] == []
    fake_repo._pubs[created_pub["id"]].update(data_mode="viewer")
    live = client.post(url, json={"html": _SHEET_PAGE, "base_version": 2}, headers=auth_headers)
    assert [notice["code"] for notice in live.json()["notices"]] == ["embeds_google_hidden"]
    assert "link instead" in live.json()["notices"][0]["message"]
    fake_repo._pubs[created_pub["id"]].update(data_mode="none", form_responses=True)
    forms = client.post(url, json={"html": _SHEET_PAGE, "base_version": 3}, headers=auth_headers)
    assert [notice["code"] for notice in forms.json()["notices"]] == ["embeds_google_hidden"]


def test_publish_does_not_warn_for_players_or_pages_without_embeds(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    _embeds_switch(monkeypatch, True)
    fake_repo._pubs[created_pub["id"]].update(data_mode="viewer")
    url = f"/api/artifacts/{created_pub['id']}/versions"
    video = client.post(url, json={"html": _VIDEO_PAGE, "base_version": 1}, headers=auth_headers)
    assert video.json()["notices"] == []
    plain = client.post(url, json={"html": "<html><body>x</body></html>", "base_version": 2}, headers=auth_headers)
    assert plain.json()["notices"] == []


def test_publish_gives_no_notice_with_the_switch_off_and_create_lists_none(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    _embeds_switch(monkeypatch, False)
    fake_repo._pubs[created_pub["id"]].update(data_mode="viewer")
    url = f"/api/artifacts/{created_pub['id']}/versions"
    off = client.post(url, json={"html": _SHEET_PAGE, "base_version": 1}, headers=auth_headers)
    assert off.json()["notices"] == []
    _embeds_switch(monkeypatch, True)
    created = client.post("/api/artifacts", json={"html": _SHEET_PAGE}, headers=auth_headers)
    assert created.status_code == 201, created.text
    assert created.json()["notices"] == []


def test_a_new_version_inherits_the_head_tags_and_an_explicit_empty_list_clears_them(client: TestClient, auth_headers):
    pub = client.post(
        "/api/artifacts", json={"markdown": "# Tagged", "keywords": ["Alpha", "beta"]}, headers=auth_headers
    ).json()
    base = f"/api/artifacts/{pub['id']}"

    def tags_of(number: int) -> list[str]:
        return client.get(f"{base}/versions/{number}", headers=auth_headers).json()["keywords"]

    v2 = client.post(f"{base}/versions", json={"markdown": "# v2", "base_version": 1}, headers=auth_headers)
    assert v2.status_code == 201, v2.text
    assert tags_of(2) == ["alpha", "beta"]

    edit = client.patch(f"{base}/versions/2/summary", json={"keywords": ["gamma"]}, headers=auth_headers)
    assert edit.status_code == 200, edit.text
    v3 = client.post(
        f"{base}/versions", json={"markdown": "# v3", "base_version": 1, "require_head": False}, headers=auth_headers
    )
    assert v3.status_code == 201, v3.text
    assert tags_of(3) == ["gamma"]

    v4 = client.post(
        f"{base}/versions", json={"markdown": "# v4", "base_version": 3, "keywords": []}, headers=auth_headers
    )
    assert v4.status_code == 201, v4.text
    assert tags_of(4) == []


def test_a_stale_base_answers_409_base_not_head_unless_require_head_is_false(
    client: TestClient, auth_headers, created_pub
):
    first = client.post(
        f"/api/artifacts/{created_pub['id']}/versions",
        json={"markdown": "# v2", "base_version": 1},
        headers=auth_headers,
    )
    assert first.status_code == 201, first.text
    for explicit in ({}, {"require_head": True}):
        stale = client.post(
            f"/api/artifacts/{created_pub['id']}/versions",
            json={"markdown": "# from v1 again", "base_version": 1, **explicit},
            headers=auth_headers,
        )
        assert stale.status_code == 409, stale.text
        body = stale.json()["detail"]
        assert body["error"] == "base_not_head" and body["head_version"] == 2
    ok = client.post(
        f"/api/artifacts/{created_pub['id']}/versions",
        json={"markdown": "# from v1", "base_version": 1, "require_head": False},
        headers=auth_headers,
    )
    assert ok.status_code == 201, ok.text


def test_comment_thread_roundtrip(client: TestClient, auth_headers, created_pub):
    thread = client.post(
        f"/api/artifacts/{created_pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "text"}, "body": "source?"},
        headers=auth_headers,
    )
    assert thread.status_code == 201, thread.text
    thread_id = thread.json()["id"]

    reply = client.post(
        f"/api/artifacts/{created_pub['id']}/comments/{thread_id}/replies",
        json={"body": "here"},
        headers=auth_headers,
    )
    assert reply.status_code == 201, reply.text

    listed = client.get(f"/api/artifacts/{created_pub['id']}/comments?status=open", headers=auth_headers).json()
    assert [t["id"] for t in listed["data"]] == [thread_id] and listed["data"][0]["kind"] == "passage"
    assert listed["counts"]["open"] == 1 and listed["may_comment"] is True and listed["may_moderate"] is True

    addressed = client.patch(
        f"/api/artifacts/{created_pub['id']}/comments/{thread_id}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=auth_headers,
    )
    assert addressed.status_code == 200, addressed.text
    assert addressed.json()["status"] == "addressed" and addressed.json()["addressed_in_version"] == 1

    deleted = client.delete(f"/api/artifacts/{created_pub['id']}/comments/{thread_id}", headers=auth_headers)
    assert deleted.status_code == 204


def test_document_comment_roundtrip(client: TestClient, auth_headers, created_pub):
    pid = created_pub["id"]
    made = client.post(
        f"/api/artifacts/{pid}/comments",
        json={"body": "## Summary\n\nRewrite section 2.", "title": "Round 1"},
        headers=auth_headers,
    )
    assert made.status_code == 201, made.text
    thread = made.json()
    assert thread["kind"] == "document" and thread["selector"] is None and thread["title"] == "Round 1"
    assert thread["version_number"] == 1 and thread["mine"] is True
    one = client.get(f"/api/artifacts/{pid}/comments/{thread['id']}", headers=auth_headers)
    assert one.status_code == 200 and one.json()["body"].startswith("## Summary")
    docs = client.get(f"/api/artifacts/{pid}/comments?kind=document", headers=auth_headers).json()["data"]
    assert [t["id"] for t in docs] == [thread["id"]]
    dismissed = client.patch(
        f"/api/artifacts/{pid}/comments/{thread['id']}",
        json={"status": "dismissed", "note": "later"},
        headers=auth_headers,
    )
    assert dismissed.json()["status"] == "dismissed" and dismissed.json()["status_note"] == "later"


def test_the_invitation_and_feedback_routes_are_gone(client: TestClient, auth_headers, created_pub):
    pid = created_pub["id"]
    for method, path in (
        ("post", f"/api/artifacts/{pid}/invitations"),
        ("get", f"/api/artifacts/{pid}/invitations"),
        ("post", f"/api/artifacts/{pid}/feedback"),
        ("get", f"/api/artifacts/{pid}/feedback"),
    ):
        response = getattr(client, method)(path, headers=auth_headers, **({"json": {}} if method == "post" else {}))
        assert response.status_code in (404, 405), (method, path, response.status_code)


def test_trash_and_purge_require_trashed_first(client: TestClient, auth_headers, created_pub):
    pid = created_pub["id"]
    purge_before_trash = client.delete(f"/api/artifacts/{pid}/purge", headers=auth_headers)
    assert purge_before_trash.status_code == 409 and purge_before_trash.json()["detail"]["error"] == "invalid_state"

    trashed = client.delete(f"/api/artifacts/{pid}", headers=auth_headers)
    assert trashed.status_code == 204
    assert client.get(f"/api/artifacts/{pid}", headers=auth_headers).json()["status"] == "trashed"

    purged = client.delete(f"/api/artifacts/{pid}/purge", headers=auth_headers)
    assert purged.status_code == 204


# ---------------------------------------------------------------------------
# Webhook "Send test" (detail-page redesign)
# ---------------------------------------------------------------------------
def test_webhook_test_route_delivers_and_reports(client, auth_headers, fake_service, monkeypatch):
    pid = client.post("/api/artifacts", json={"markdown": "# Hooked"}, headers=auth_headers).json()["id"]
    seen: dict = {}

    def _send(*, artifact_id, webhook_id):
        seen["args"] = (artifact_id, webhook_id)
        return {"status_code": 204, "ok": True, "error": None, "duration_ms": 12}

    monkeypatch.setattr(fake_service, "send_test_webhook", _send)
    r = client.post(f"/api/artifacts/{pid}/webhooks/awh_1/test", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"status_code": 204, "ok": True, "error": None, "duration_ms": 12}
    assert seen["args"] == (pid, "awh_1")


def test_webhook_test_route_answers_200_when_the_receiver_fails(client, auth_headers, fake_service, monkeypatch):
    """A failing receiver is the answer being asked for, not an API error."""
    pid = client.post("/api/artifacts", json={"markdown": "# Hooked"}, headers=auth_headers).json()["id"]
    monkeypatch.setattr(
        fake_service,
        "send_test_webhook",
        lambda **_: {"status_code": None, "ok": False, "error": "timed out", "duration_ms": 10000},
    )
    r = client.post(f"/api/artifacts/{pid}/webhooks/awh_1/test", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["ok"] is False and r.json()["error"] == "timed out"


def test_webhook_routes_never_return_the_signing_key(client, auth_headers, fake_service, monkeypatch):
    """``signing_key`` is the HMAC signing key (the one-time
    secret) — neither list nor create may return it, even if a service
    implementation hands it up."""
    pid = client.post("/api/artifacts", json={"markdown": "# Hooked"}, headers=auth_headers).json()["id"]
    leaky = {"id": "awh_1", "url": "https://example.com/hook", "events": ["read"], "signing_key": "k" * 64}
    monkeypatch.setattr(fake_service, "list_webhooks", lambda _pid: [dict(leaky)])
    monkeypatch.setattr(fake_service, "create_webhook", lambda **_: {**leaky, "secret": "plain"})

    listed = client.get(f"/api/artifacts/{pid}/webhooks", headers=auth_headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["data"] and all("signing_key" not in w for w in listed.json()["data"])

    created = client.post(
        f"/api/artifacts/{pid}/webhooks",
        json={"url": "https://example.com/hook", "events": ["read"]},
        headers=auth_headers,
    )
    assert created.status_code == 201, created.text
    assert "signing_key" not in created.json()
    assert created.json()["secret"] == "plain"  # the one-time plaintext stays


def test_webhook_test_route_404s_an_unknown_webhook(client, auth_headers, fake_service, monkeypatch):
    from src.artifacts.errors import NotFound

    pid = client.post("/api/artifacts", json={"markdown": "# Hookless"}, headers=auth_headers).json()["id"]

    def _send(*, artifact_id, webhook_id):
        raise NotFound("no such webhook")

    monkeypatch.setattr(fake_service, "send_test_webhook", _send)
    r = client.post(f"/api/artifacts/{pid}/webhooks/awh_missing/test", headers=auth_headers)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# DuckDB fail-clean contract — no override, hits the REAL PG-only repos
# ---------------------------------------------------------------------------
def test_admin_usage_is_typed_501_on_duckdb_backend(seeded_app):
    r = seeded_app["client"].get(
        "/api/admin/artifacts/usage", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def test_design_systems_list_is_typed_501_on_duckdb_backend(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    r = seeded_app["client"].get(
        "/api/design-systems", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert r.status_code == 501 and r.json()["error"] == "requires_postgres_backend"


def test_reply_length_limit_is_the_services_own():
    """The REST reply model and the service validator (which the reader
    host's reply path also uses) share ONE limit."""
    from app.api.artifact_comments import ReplyCreate
    from src.artifacts.selectors import MAX_BODY_CHARS

    ReplyCreate(body="x" * MAX_BODY_CHARS)
    with pytest.raises(ValueError):
        ReplyCreate(body="x" * (MAX_BODY_CHARS + 1))


# ---------------------------------------------------------------------------
# a write's result says WHICH document it landed on, with a link (#2983)
# ---------------------------------------------------------------------------
def test_a_new_comment_names_its_artifact_and_links_to_the_thread(client: TestClient, auth_headers, created_pub):
    """The chat agent confirmed "Posted as one document comment on version 1
    — thread pct_…" and the reader looked for it on the wrong document. The
    created thread now carries the artifact's title (author data) and the
    most direct link that resolves: the review page — the HEAD's, never
    `?v=<older>`: the page's composer posts to the head whatever version its
    frame shows, so a link opening an older version would have readers
    comment on a version they were not looking at — focused on the thread."""
    pid = created_pub["id"]
    made = client.post(
        f"/api/artifacts/{pid}/comments",
        json={"body": "## Summary\n\nRewrite section 2.", "title": "Round 1"},
        headers=auth_headers,
    )
    assert made.status_code == 201, made.text
    thread = made.json()
    assert thread["artifact_title"] == created_pub["title"]
    assert thread["url"] == f"{created_pub['url']}/review#rv-thread-{thread['id']}"

    reply = client.post(
        f"/api/artifacts/{pid}/comments/{thread['id']}/replies", json={"body": "here"}, headers=auth_headers
    )
    assert reply.status_code == 201, reply.text
    assert reply.json()["artifact_title"] == created_pub["title"]
    assert reply.json()["url"] == f"{created_pub['url']}/review#rv-reply-{reply.json()['id']}"

    one = client.get(f"/api/artifacts/{pid}/comments/{thread['id']}", headers=auth_headers).json()
    assert "artifact_title" not in one
    assert one["url"] == thread["url"]
    assert one["replies"][0]["url"] == reply.json()["url"]
    listed = client.get(f"/api/artifacts/{pid}/comments", headers=auth_headers).json()["data"][0]
    assert listed["url"] == thread["url"]
    assert listed["replies"][0]["url"] == reply.json()["url"]


def test_a_published_version_already_names_its_artifact(client: TestClient, auth_headers, created_pub):
    r = client.post(
        f"/api/artifacts/{created_pub['id']}/versions",
        json={"markdown": "# Q3 v2", "base_version": 1, "title": "Q3 v2"},
        headers=auth_headers,
    )
    assert r.status_code == 201, r.text
    assert r.json()["url"] == created_pub["url"] and r.json()["title"] == "Q3 v2"


def test_comment_url_for_needs_a_reader_host():
    from src.artifacts.service import comment_url_for

    artifact = {"share_id": "ShareTok_1"}
    assert comment_url_for(artifact, {"host": "hub.example.com"}, "pct_1") == (
        "https://hub.example.com/p/ShareTok_1/review#rv-thread-pct_1"
    )
    assert comment_url_for(artifact, {}, "pct_1") is None
    assert comment_url_for({"share_id": ""}, {"host": "h"}, "pct_1") is None
    assert comment_url_for(artifact, {"host": "hub.example.com"}, "") is None


def test_chat_suggested_questions_follow_the_instance_switch_over_the_api(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    """Review round: with ``artifacts.chat.enabled`` off, every read answers
    an empty list (the stored list is kept), a non-empty write is still
    ``409 artifact_chat_disabled``, and clearing is allowed."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    url = f"/api/artifacts/{created_pub['id']}"
    r = client.patch(url, json={"chat_suggested_questions": ["Why?"]}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["chat_suggested_questions"] == ["Why?"]

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    body = client.get(url, headers=auth_headers).json()
    assert body["chat_suggested_questions"] == [] and body["chat_available"] is False
    rows = client.get("/api/artifacts", headers=auth_headers).json()["data"]
    assert next(r for r in rows if r["id"] == created_pub["id"])["chat_suggested_questions"] == []
    assert fake_repo._pubs[created_pub["id"]]["chat_suggested_questions"] == ["Why?"]
    r = client.patch(url, json={"chat_suggested_questions": ["Again?"]}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "artifact_chat_disabled"
    r = client.patch(url, json={"chat_suggested_questions": []}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert fake_repo._pubs[created_pub["id"]]["chat_suggested_questions"] is None

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert client.get(url, headers=auth_headers).json()["chat_suggested_questions"] == []


def test_chat_suggested_questions_round_trip_over_the_api(
    client: TestClient, auth_headers, created_pub, fake_repo, monkeypatch
):
    """Issue #2983: ``PATCH`` accepts ``chat_suggested_questions`` (a list;
    ``[]`` or an explicit ``null`` clears, an omitted key leaves it), the
    service normalises it, and every artifact response carries the list —
    empty when none are set — for its readers."""
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    assert created_pub["chat_suggested_questions"] == []
    url = f"/api/artifacts/{created_pub['id']}"

    r = client.patch(url, json={"chat_suggested_questions": [" Why? ", "", "why?", "How?"]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["chat_suggested_questions"] == ["Why?", "How?"]
    assert fake_repo._pubs[created_pub["id"]]["chat_suggested_questions"] == ["Why?", "How?"]

    r = client.patch(url, json={"chat_enabled": True}, headers=auth_headers)  # untouched: the key was not sent
    assert r.status_code == 200 and r.json()["chat_suggested_questions"] == ["Why?", "How?"]
    assert client.get(url, headers=auth_headers).json()["chat_suggested_questions"] == ["Why?", "How?"]

    r = client.patch(url, json={"chat_suggested_questions": ["a\nb"]}, headers=auth_headers)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_chat_questions"
    # Review round: a wrong SHAPE is the service's typed 422 too, not
    # FastAPI's generic one — the caller gets the documented error code.
    for bad in ("Why?", [3], ["Why?", None], [{"q": "x"}]):
        r = client.patch(url, json={"chat_suggested_questions": bad}, headers=auth_headers)
        assert r.status_code == 422, (bad, r.text)
        assert r.json()["detail"]["error"] == "invalid_chat_questions", (bad, r.text)

    r = client.patch(url, json={"chat_suggested_questions": []}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["chat_suggested_questions"] == []
    assert fake_repo._pubs[created_pub["id"]]["chat_suggested_questions"] is None
    client.patch(url, json={"chat_suggested_questions": ["Again?"]}, headers=auth_headers)
    r = client.patch(url, json={"chat_suggested_questions": None}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["chat_suggested_questions"] == []


def test_chat_suggested_questions_are_refused_while_the_switch_is_off(
    client: TestClient, auth_headers, created_pub, monkeypatch
):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    r = client.patch(
        f"/api/artifacts/{created_pub['id']}", json={"chat_suggested_questions": ["Why?"]}, headers=auth_headers
    )
    assert r.status_code == 409 and r.json()["detail"]["error"] == "artifact_chat_disabled"


# -- request-body cap (ArtifactsBodyLimitMiddleware) -------------------------

_BODY_CAP_HTML = 200_000
_BODY_CAP = 6 * _BODY_CAP_HTML + 1024 * 1024


@pytest.fixture
def _small_limits(monkeypatch):
    import app.instance_config as ic

    real = ic.artifacts_limits

    def limited():
        out = real()
        out["max_html_bytes"] = _BODY_CAP_HTML
        return out

    monkeypatch.setattr(ic, "artifacts_limits", limited)


def _assert_too_large(r):
    assert r.status_code == 413, r.text
    assert r.json()["detail"]["error"] == "too_large"


@pytest.mark.parametrize("path", ["/api/mcp/http", "/api/mcp/http/", "/api/mcp/messages/"])
def test_an_mcp_body_over_the_cap_is_413(_small_limits, client: TestClient, auth_headers, path):
    r = client.post(
        path,
        content=b"x" * (_BODY_CAP + 1),
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    _assert_too_large(r)


def test_content_length_over_cap_is_413(_small_limits, client: TestClient, auth_headers):
    r = client.post(
        "/api/artifacts",
        content=b"x" * (_BODY_CAP + 1),
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    _assert_too_large(r)


def test_the_refusal_hint_names_the_setting_that_binds_each_path(
    _small_limits, monkeypatch, client: TestClient, auth_headers
):
    import app.instance_config as ic
    from app.middleware.artifacts_body_limit import _body_cap

    real = ic.artifacts_limits
    monkeypatch.setattr(ic, "artifacts_limits", lambda: {**real(), "max_working_copy_bytes": 100_000})
    headers = {**auth_headers, "Content-Type": "application/json"}

    def hint(method: str, path: str) -> str:
        r = client.request(method, path, content=b"x" * (_body_cap(path) + 1), headers=headers)
        _assert_too_large(r)
        return r.json()["detail"]["hint"]

    assert "max_html_bytes" in hint("POST", "/api/artifacts")
    assert "max_working_copy_bytes" in hint("PUT", "/api/artifacts/working-copies/wc1")
    cover = hint("POST", "/api/artifacts/working-copies/wc1/publish")
    assert "cover" in cover and "max_html_bytes" not in cover and "max_working_copy_bytes" not in cover


def test_streamed_body_over_cap_is_413(_small_limits, client: TestClient, auth_headers):
    def chunks():
        for _ in range(4):
            yield b"x" * (_BODY_CAP // 2)

    r = client.post(
        "/api/artifacts",
        content=chunks(),  # generator -> chunked, no Content-Length
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    _assert_too_large(r)


def test_under_cap_publish_still_works(_small_limits, client: TestClient, auth_headers):
    r = client.post("/api/artifacts", json={"markdown": "# ok"}, headers=auth_headers)
    assert r.status_code == 201, r.text


def test_escaped_non_ascii_at_the_html_limit_is_not_refused(
    monkeypatch, client: TestClient, auth_headers, fake_service
):
    import json

    import app.instance_config as ic

    # Big enough that the 1 MiB overhead cannot hide the escaping growth.
    limit = 2_000_000
    real = ic.artifacts_limits
    monkeypatch.setattr(ic, "artifacts_limits", lambda: {**real(), "max_html_bytes": limit})
    # The service captured its limits at construction; raise it too (with room
    # for the wrapper the build adds) so the publish itself must succeed, not
    # merely get past the middleware.
    monkeypatch.setitem(fake_service.limits, "max_html_bytes", limit + 100_000)
    # A 2-byte UTF-8 char sent as \u00e9 (6 bytes); html AND source at the limit.
    text = "\u00e9" * (limit // 2)
    body = json.dumps({"html": text, "markdown_source": text}, ensure_ascii=True).encode()
    assert len(body) > 2 * limit + 1024 * 1024  # what a UTF-8-sized cap would refuse
    r = client.post("/api/artifacts", content=body, headers={**auth_headers, "Content-Type": "application/json"})
    assert r.status_code == 201, r.text


def test_other_paths_are_not_limited(_small_limits, client: TestClient, auth_headers):
    r = client.post(
        "/api/not-artifacts",
        content=b"x" * (_BODY_CAP + 1),
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert r.status_code != 413


def test_page_data_says_whether_the_viewer_serves_the_artifact_page(client: TestClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_artifact_viewer_enabled", lambda: True)
    assert client.get("/api/page-data/artifacts", headers=auth_headers).json()["viewer"] is True
    monkeypatch.setattr("app.instance_config.get_artifact_viewer_enabled", lambda: False)
    assert client.get("/api/page-data/artifacts", headers=auth_headers).json()["viewer"] is False


def test_viewer_context_names_the_systems_and_checkable_numbers(
    client: TestClient, auth_headers, created_pub, monkeypatch
):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    monkeypatch.setattr(
        "app.artifacts.page_context._head_content_system",
        lambda ref, user: {"label": "Board voice v2", "href": "/artifacts/content-systems/x@2"},
    )
    monkeypatch.setattr(
        "app.artifacts.page_context._head_design_system", lambda ref, state: {"label": "Brand v3", "href": None}
    )
    monkeypatch.setattr("app.api.artifacts_reader.verifiable_numbers_capability", lambda pub, signed_in: True)
    viewer = client.get(f"/api/artifacts/{created_pub['id']}?include=viewer", headers=auth_headers).json()["viewer"]
    assert viewer["numbers"] is True
    assert viewer["content_system"] == {"label": "Board voice v2", "href": "/artifacts/content-systems/x@2"}
    assert viewer["design_system"] == {"label": "Brand v3", "href": None}


def test_viewer_sharing_says_private_until_someone_else_has_access(
    client: TestClient, auth_headers, created_pub, monkeypatch
):
    monkeypatch.setattr("app.api.chat.user_may_start_chat", lambda app, user: True)
    url = f"/api/artifacts/{created_pub['id']}?include=viewer"
    monkeypatch.setattr("app.web.artifact_page_state.artifact_shared_with", lambda repo, artifact_id: [])
    monkeypatch.setattr(
        "src.repositories.artifacts_repo", lambda: type("R", (), {"user_grants_for": lambda self, i: []})()
    )
    assert client.get(url, headers=auth_headers).json()["viewer"]["sharing"]["level"] == "private"
    monkeypatch.setattr(
        "app.web.artifact_page_state.artifact_shared_with",
        lambda repo, artifact_id: [{"id": "g1", "name": "Finance", "level": "read", "is_everyone": False}],
    )
    assert client.get(url, headers=auth_headers).json()["viewer"]["sharing"] == {
        "level": "groups",
        "groups": ["Finance"],
        "people": 0,
    }


def test_instance_view_with_an_unreadable_space_is_still_refused(client: TestClient, auth_headers, monkeypatch):
    monkeypatch.setattr("app.api.artifacts._spaces_on", lambda: True)
    params = {"view": "instance", "space": "no-such-space"}
    for path in ("/api/artifacts", "/api/artifacts/facets"):
        r = client.get(path, params=params, headers=auth_headers)
        assert r.status_code == 403, (path, r.text)
        assert r.json()["detail"]["error"] == "admin_required"


def test_space_fields_read_member_access_in_batches_of_a_thousand(monkeypatch):
    from app.api import artifacts as api

    members = [f"m{i:04d}" for i in range(2300)]
    summary = {"spaces": {"s"}, "counts": {"s": members}, "memberships": {"m0001": ["s"]}}
    spaces_repo = MagicMock()
    spaces_repo.list_summaries.return_value = summary
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces_repo)
    batches: list[int] = []

    def levels(user, artifacts, repo=None):
        batches.append(len(artifacts))
        assert len(artifacts) <= 1000
        return {key: "read" for key in artifacts}

    monkeypatch.setattr("app.artifacts.access.effective_levels", levels)
    svc = MagicMock()
    svc.repo.get_many.side_effect = lambda ids: {i: {"id": i, "title": i.upper(), "status": "final"} for i in ids}
    rows = [{"id": "s"}, {"id": "m0001"}]
    api._add_space_fields(object(), rows, svc)
    assert batches == [1000, 1000, 301]
    assert rows[0]["is_space"] is True
    assert rows[0]["space_member_count"] == 2300
    assert rows[0]["space_preview"] == ["M0000", "M0001", "M0002"]
    assert rows[1]["space_preview"] is None
    assert rows[1]["spaces"] == [{"id": "s", "title": "S"}]


def test_space_preview_names_only_members_the_caller_can_open_in_space_order(monkeypatch):
    from types import SimpleNamespace

    from app.api import artifacts as api

    stored = {
        "s": {"id": "s", "title": "Handbook", "status": "final"},
        "b": {"id": "b", "title": "Budget", "status": "final"},
        "x": {"id": "x", "title": "Salaries", "status": "final"},
        "t": {"id": "t", "title": "Old", "status": "trashed"},
        "a": {"id": "a", "title": "Travel", "status": "final"},
        "e": {"id": "e", "title": "Expenses", "status": "final"},
        "f": {"id": "f", "title": "Fourth", "status": "final"},
    }
    spaces_repo = SimpleNamespace(
        list_summaries=lambda ids: {
            "spaces": {"s"},
            "counts": {"s": ["b", "x", "t", "a", "e", "f"]},
            "memberships": {},
        }
    )
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces_repo)
    monkeypatch.setattr(
        "app.artifacts.access.effective_levels",
        lambda user, artifacts, repo=None: {key: None if key == "x" else "read" for key in artifacts},
    )
    svc = SimpleNamespace(repo=SimpleNamespace(get_many=lambda ids: {i: stored[i] for i in ids if i in stored}))
    rows = [{"id": "s"}]
    api._add_space_fields(object(), rows, svc)
    assert (rows[0]["space_member_count"], rows[0]["space_locked_count"]) == (5, 1)
    assert rows[0]["space_preview"] == ["Budget", "Travel", "Expenses"]
    assert [item["id"] for item in rows[0]["space_preview_items"]] == ["b", "a", "e"]
    assert all(item["thumb"] is None for item in rows[0]["space_preview_items"])


def test_space_preview_items_carry_member_pictures_under_the_viewers_levels(monkeypatch):
    from types import SimpleNamespace

    from app.api import artifacts as api
    from src.artifacts import thumbs

    stored = {
        "s": {"id": "s", "title": "Handbook", "status": "final"},
        "b": {"id": "b", "title": "Budget", "status": "final"},
        "x": {"id": "x", "title": "Salaries", "status": "final"},
        "a": {"id": "a", "title": "Travel", "status": "final"},
    }
    heads = {
        "b": {"id": "b", "cover_key": "covers/b.png"},
        "a": {"id": "a"},
        "x": {"id": "x", "cover_key": "covers/x.png"},
    }
    spaces_repo = SimpleNamespace(
        list_summaries=lambda ids: {"spaces": {"s"}, "counts": {"s": ["b", "x", "a"]}, "memberships": {}}
    )
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces_repo)
    monkeypatch.setattr(
        "app.artifacts.access.effective_levels",
        lambda user, artifacts, repo=None: {key: None if key == "x" else "read" for key in artifacts},
    )
    monkeypatch.setattr(thumbs, "enabled", lambda: True)
    asked: list[list[str]] = []
    seen_levels: dict = {}

    def thumb_fields(user, rows, levels=None):
        seen_levels.update(levels or {})
        for row in rows:
            row["thumb"] = {"widths": [240], "sha": {"240": f"sha-{row['id']}"}, "placeholder": "data:"}

    monkeypatch.setattr(thumbs, "thumb_fields", thumb_fields)

    def get_many_with_heads(ids):
        asked.append(list(ids))
        return {i: heads[i] for i in ids if i in heads}

    svc = SimpleNamespace(
        repo=SimpleNamespace(
            get_many=lambda ids: {i: stored[i] for i in ids if i in stored},
            get_many_with_heads=get_many_with_heads,
        )
    )
    rows = [{"id": "s"}]
    api._add_space_fields(object(), rows, svc)
    assert asked == [["a", "b"]]
    assert seen_levels["x"] is None
    items = {item["id"]: item for item in rows[0]["space_preview_items"]}
    assert set(items) == {"b", "a"}
    assert items["b"]["thumb"]["sha"] == {"240": "sha-b"}
    assert items["a"]["thumb"] is None


def test_space_member_count_includes_locked_members_and_says_how_many(monkeypatch):
    from types import SimpleNamespace

    from app.api import artifacts as api

    stored = {
        "s": {"id": "s", "title": "Handbook", "status": "final"},
        "open": {"id": "open", "title": "Travel", "status": "final"},
        "locked": {"id": "locked", "title": "Salaries", "status": "final"},
        "gone": {"id": "gone", "title": "Old", "status": "trashed"},
    }
    summary = {"spaces": {"s"}, "counts": {"s": ["open", "locked", "gone", "deleted"]}, "memberships": {}}
    monkeypatch.setattr(
        "src.repositories.artifact_spaces_repo", lambda: SimpleNamespace(list_summaries=lambda ids: summary)
    )
    monkeypatch.setattr(
        "app.artifacts.access.effective_levels",
        lambda user, artifacts, repo=None: {key: None if key == "locked" else "read" for key in artifacts},
    )
    svc = SimpleNamespace(repo=SimpleNamespace(get_many=lambda ids: {i: stored[i] for i in ids if i in stored}))
    rows = [{"id": "s"}, {"id": "open"}]
    api._add_space_fields(object(), rows, svc)
    assert (rows[0]["space_member_count"], rows[0]["space_locked_count"]) == (2, 1)
    assert (rows[1]["space_member_count"], rows[1]["space_locked_count"]) == (None, None)


def test_space_counts_only_name_spaces_the_caller_can_read(monkeypatch):
    from types import SimpleNamespace

    from app.api import artifacts as api

    stored = {
        "open": {"id": "open", "title": "Handbook", "status": "final"},
        "locked": {"id": "locked", "title": "Salaries", "status": "final"},
        "gone": {"id": "gone", "title": "Old", "status": "trashed"},
        "plain": {"id": "plain", "title": "Not a space", "status": "final"},
        "big": {"id": "big", "title": "Policies", "status": "final"},
    }
    spaces_repo = SimpleNamespace(
        list_summaries=lambda ids: {"spaces": {"open", "locked", "gone", "big"}, "counts": {}, "memberships": {}}
    )
    monkeypatch.setattr("src.repositories.artifact_spaces_repo", lambda: spaces_repo)
    monkeypatch.setattr(
        "app.artifacts.access.effective_levels",
        lambda user, artifacts, repo=None: {key: None if key == "locked" else "read" for key in artifacts},
    )
    svc = SimpleNamespace(repo=SimpleNamespace(get_many=lambda ids: {i: stored[i] for i in ids if i in stored}))
    counts = [
        {"space": key, "count": n} for key, n in (("open", 2), ("locked", 5), ("gone", 1), ("plain", 1), ("big", 4))
    ]
    assert api._readable_space_counts(object(), svc, counts) == [
        {"space": "big", "title": "Policies", "count": 4},
        {"space": "open", "title": "Handbook", "count": 2},
    ]
    assert api._readable_space_counts(object(), svc, []) == []


def test_space_facets_keep_naming_the_chosen_space_with_no_matches():
    from app.api.artifacts import _with_chosen_space

    counted = [{"space": "S1", "count": 4}]
    assert _with_chosen_space(counted, "S2") == [*counted, {"space": "S2", "count": 0}]
    assert _with_chosen_space(counted, "S1") == counted
    assert _with_chosen_space(counted, None) == counted
    assert _with_chosen_space(counted, "-unreadable-") == counted
