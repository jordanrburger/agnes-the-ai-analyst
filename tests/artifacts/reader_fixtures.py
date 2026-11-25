"""Shared fixtures for the reader-host tests (spec §8).

The reader host is a *routing* surface: what the four test files below
exercise is which credential authorises what, which headers a response
carries, and how the handoff redirect chain behaves — none of which needs a
real Postgres or a real bucket. So the service is faked at the seam the router
actually uses (``src.artifacts.service.service`` and
``src.repositories.artifacts_repo``), and one PG-backed round trip in
``tests/db_pg/test_artifacts_reader_pg.py`` proves the seam matches
reality.

The fake is deliberately dumb: dicts in, dicts out, no validation. A test
that needs real service behaviour (retention, quotas, anchor verification)
belongs in ``tests/artifacts/test_service.py``, which runs against
Postgres.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
MAIN_URL = "https://agnes.example.com"


def make_artifact(**over: Any) -> dict:
    """An artifacts row, with every column the reader reads."""
    row = {
        "id": "pub_1",
        "share_id": "sharE1",
        "owner_user_id": "owner-1",
        "created_by_agent_id": None,
        "created_by_context": None,
        "title": "Quarterly report",
        "visibility": "public",
        "instance_audience": "shared",
        "password_hash": None,
        "password_epoch": 0,
        "status": "draft",
        "trashed_at": None,
        "head_mode": "latest",
        "head_version": 1,
        "next_version": 2,
        "comments_open": True,
        "comments_visible": True,
        "reader_menu": True,
        "design_system_ref": None,
        "created_at": "2026-09-15T10:00:00+00:00",
        "updated_at": "2026-09-15T10:00:00+00:00",
    }
    row.update(over)
    return row


def make_version(number: int = 1, **over: Any) -> dict:
    row = {
        "artifact_id": "pub_1",
        "number": number,
        "state": "live",
        "title": "Quarterly report",
        "note": None,
        "base_version": None,
        "source_type": "markdown",
        "html_key": f"artifacts/pub_1/v{number}/index.html",
        "source_key": f"artifacts/pub_1/v{number}/source.md",
        "html_bytes": 42,
        "html_sha256": "0" * 64,
        "author_user_id": "owner-1",
        "reserved_at": "2026-09-15T10:00:00+00:00",
    }
    row.update(over)
    return row


class FakeRepo:
    """Just enough of ``ArtifactsPgRepository`` for the reader routes."""

    def __init__(self, artifact: dict, versions: list[dict]) -> None:
        self.artifact = artifact
        self.versions = versions
        self.counters: dict[tuple[str, str, str], int] = {}
        self.engine = _FakeEngine(self)

    # -- reads used by the reader ------------------------------------
    def get(self, artifact_id: str) -> dict | None:
        return self.artifact if artifact_id == self.artifact["id"] else None

    def get_by_share_id(self, share_id: str) -> dict | None:
        return self.artifact if share_id == self.artifact["share_id"] else None

    def get_version(self, artifact_id: str, number: int) -> dict | None:
        for row in self.versions:
            if row["number"] == int(number):
                return row
        return None

    def list_versions(self, artifact_id: str, *, states: tuple[str, ...] = ("live",)) -> list[dict]:
        return [row for row in self.versions if row["state"] in states]

    def level_for_groups(self, artifact_id: str, group_ids: list[str]) -> str | None:
        return None

    def has_read_grant(self, artifact_id: str, group_ids: list[str], *, include_everyone: bool) -> bool:
        return False

    def user_level(self, artifact_id: str, user_id: str) -> str | None:
        return None

    def share_user_ids(self, artifact_id: str) -> list[str]:
        return []

    def bump_counter(self, conn: Any, scope: str, key: str, bucket: str) -> int:
        composite = (scope, key, bucket)
        self.counters[composite] = self.counters.get(composite, 0) + 1
        return self.counters[composite]


class _FakeEngine:
    """``repo.engine.begin()`` as a no-op context manager."""

    def __init__(self, repo: FakeRepo) -> None:
        self.repo = repo

    def begin(self):
        class _Ctx:
            def __enter__(self_inner):
                return None

            def __exit__(self_inner, *exc):
                return False

        return _Ctx()


_PREVIEW_META = re.compile(r"<meta (?:property|name)=\"(?:og|twitter):[^\"]*\" content=\"[^\"]*\">\n")


def strip_preview(text: str) -> str:
    return _PREVIEW_META.sub("", text)


class FakeService:
    """The three service calls the reader host makes, plus the store."""

    def __init__(self, repo: FakeRepo, html: bytes = b"<html><body>Hello world</body></html>") -> None:
        self.repo = repo
        self.html = html
        self.closed: list[str] = []
        self.store = _FakeStore()
        #: Groups the artifact is shared with, for the live-data audience
        #: rule (wave 2). Empty by default: sharing is not what the reader
        #: fixtures are about, and an empty set satisfies every audience.
        self.share_groups: list[str] = []
        #: Threads ``list_comments`` answers with, and the calls the comment
        #: write routes made (the reader host is a routing surface; what a
        #: service call DOES is tested against Postgres).
        self.threads: list[dict] = []
        self.comment_calls: list[tuple[str, dict]] = []
        self.limits = {"form_response_max_bytes": 32768}

    def read_html(self, artifact_id: str, number: int | None = None, *, version: dict | None = None) -> Iterator[bytes]:
        chunks = [self.html[i : i + 8] for i in range(0, len(self.html), 8)]
        closed = self.closed

        def _gen():
            try:
                yield from chunks
            finally:
                closed.append(f"{artifact_id}/v{number}")

        return _gen()

    def read_source(self, artifact_id: str, number: int | None = None):
        return "text/markdown; charset=utf-8", "# Hello"

    def presign_download(self, artifact_id: str, number: int | None = None, *, kind: str = "raw") -> str:
        return f"https://signed.example/{artifact_id}/v{number}"

    def diff(self, artifact_id: str, a: int, b: int, fmt: str = "unified"):
        return "text/plain; charset=utf-8", f"--- v{a}\n+++ v{b}\n"

    def export_markdown(self, artifact_id: str, number=None, *, client_key=None):
        return "quarterly-report.md", "text/markdown; charset=utf-8", "# Hello", "original"

    def share_group_ids(self, artifact_id: str) -> list[str]:
        return list(self.share_groups)

    def reader_urls(self, artifact: dict) -> dict:
        return {"url": f"{BASE_URL}/p/{artifact['share_id']}"}

    def cover_row(self, artifact: dict, *, audience: str | None = None) -> dict:
        return {**artifact, "head_cover_key": None, "head_cover_sha256": None, "head_summary": None, "owner_name": None}

    # -- comments ---------------------------------------------------
    def list_comments(self, **kwargs) -> dict:
        from app.artifacts.access import may_comment

        actor = kwargs.get("actor") or {}
        level = actor.get("level")
        return {
            "data": list(self.threads),
            "scope": "all",
            "counts": {"open": len(self.threads), "addressed": 0, "dismissed": 0},
            "may_comment": bool(actor.get("id")) and may_comment(level, self.repo.artifact),
            "may_moderate": level in ("manage", "owner", "admin"),
        }

    def create_comment(self, **kwargs) -> dict:
        self.comment_calls.append(("create", kwargs))
        kind = "passage" if kwargs.get("selector") else "document"
        return {"id": "pct_1", "kind": kind, "version_number": kwargs.get("version_number") or 1}

    def reply(self, **kwargs) -> dict:
        self.comment_calls.append(("reply", kwargs))
        return {"id": "pcr_1"}

    def set_comment_status(self, **kwargs) -> dict:
        self.comment_calls.append(("status", kwargs))
        return {
            "id": kwargs["thread_id"],
            "status": kwargs["status"],
            "addressed_in_version": kwargs.get("addressed_in_version"),
        }

    def delete_thread(self, **kwargs) -> None:
        self.comment_calls.append(("delete", kwargs))


class _FakeStore:
    bucket = "test-bucket"
    can_presign = True

    def get_bytes(self, key: str) -> bytes | None:
        return None

    def last_modified(self, key: str) -> None:
        return None


class FakeComments:
    def __init__(self, threads: list[dict] | None = None) -> None:
        self.threads = threads or []

    def list_threads(self, artifact_id: str, *, version_number: int | None = None) -> list[dict]:
        return list(self.threads)


@pytest.fixture
def artifact() -> dict:
    return make_artifact()


@pytest.fixture
def reader_state(artifact, monkeypatch):
    """Point the reader's three seams at in-memory doubles.

    Patched where they are LOOKED UP (``src.repositories.artifacts_repo``,
    ``src.artifacts.service.service``) rather than through FastAPI
    dependency overrides: the router resolves both lazily inside the handlers
    and the auth resolver, which is what keeps a PG-only feature from being
    imported on a DuckDB instance — so a dependency override would miss half
    the call sites.
    """
    repo = FakeRepo(artifact, [make_version(1)])
    svc = FakeService(repo)
    comments = FakeComments()

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.artifact_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    return {"repo": repo, "service": svc, "comments": comments, "artifact": artifact}


@pytest.fixture
def artifacts_on(monkeypatch):
    """Enable artifacts on ``HOST`` and give the instance a public URL."""
    config = {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
    }
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: config)
    monkeypatch.setenv("PUBLIC_URL", MAIN_URL)
    return config


@pytest.fixture
def reader_client(shared_app, artifacts_on, reader_state, tmp_path, monkeypatch) -> TestClient:
    """A client whose requests look like they arrived on the reader host."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


@pytest.fixture
def main_client(shared_app, artifacts_on, reader_state, tmp_path, monkeypatch) -> TestClient:
    """A client on the MAIN origin, for the handoff half and the 404 proof."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=MAIN_URL)
