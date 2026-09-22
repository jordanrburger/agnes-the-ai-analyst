"""Shared fixtures for the reader-host tests (spec §8).

The reader host is a *routing* surface: what the four test files below
exercise is which credential authorises what, which headers a response
carries, and how the handoff redirect chain behaves — none of which needs a
real Postgres or a real bucket. So the service is faked at the seam the router
actually uses (``src.artifacts.service.service`` and
``src.repositories.publications_repo``), and one PG-backed round trip in
``tests/db_pg/test_publications_reader_pg.py`` proves the seam matches
reality.

The fake is deliberately dumb: dicts in, dicts out, no validation. A test
that needs real service behaviour (retention, quotas, anchor verification)
belongs in ``tests/publications/test_service.py``, which runs against
Postgres.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

HOST = "hub.agnes.example.com"
BASE_URL = f"https://{HOST}"
MAIN_URL = "https://agnes.example.com"


def make_publication(**over: Any) -> dict:
    """A publications row, with every column the reader reads."""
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
        "accept_versions_mode": "off",
        "comments_mode": "anyone",
        "reader_menu": True,
        "design_system_ref": None,
        "created_at": "2026-09-15T10:00:00+00:00",
        "updated_at": "2026-09-15T10:00:00+00:00",
    }
    row.update(over)
    return row


def make_version(number: int = 1, **over: Any) -> dict:
    row = {
        "publication_id": "pub_1",
        "number": number,
        "state": "live",
        "title": "Quarterly report",
        "note": None,
        "base_version": None,
        "source_type": "markdown",
        "html_key": f"publications/pub_1/v{number}/index.html",
        "source_key": f"publications/pub_1/v{number}/source.md",
        "html_bytes": 42,
        "html_sha256": "0" * 64,
        "author_user_id": "owner-1",
        "author_guest_id": None,
        "created_at": "2026-09-15T10:00:00+00:00",
    }
    row.update(over)
    return row


class FakeRepo:
    """Just enough of ``PublicationsPgRepository`` for the reader routes."""

    def __init__(self, publication: dict, versions: list[dict]) -> None:
        self.publication = publication
        self.versions = versions
        self.counters: dict[tuple[str, str, str], int] = {}
        self.invitations: list[dict] = []
        self.engine = _FakeEngine(self)

    # -- reads used by the reader ------------------------------------
    def get(self, publication_id: str) -> dict | None:
        return self.publication if publication_id == self.publication["id"] else None

    def get_by_share_id(self, share_id: str) -> dict | None:
        return self.publication if share_id == self.publication["share_id"] else None

    def get_version(self, publication_id: str, number: int) -> dict | None:
        for row in self.versions:
            if row["number"] == int(number):
                return row
        return None

    def list_versions(self, publication_id: str, *, states: tuple[str, ...] = ("live", "proposed")) -> list[dict]:
        return [row for row in self.versions if row["state"] in states]

    def level_for_groups(self, publication_id: str, group_ids: list[str]) -> str | None:
        return None

    def invitations_for(self, publication_id: str) -> list[dict]:
        return list(self.invitations)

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


class FakeService:
    """The three service calls the reader host makes, plus the store."""

    def __init__(self, repo: FakeRepo, html: bytes = b"<html><body>Hello world</body></html>") -> None:
        self.repo = repo
        self.html = html
        self.closed: list[str] = []
        self.store = _FakeStore()
        self.guests: dict[tuple[str, str], dict] = {}
        #: Groups the publication is shared with, for the live-data audience
        #: rule (wave 2). Empty by default: sharing is not what the reader
        #: fixtures are about, and an empty set satisfies every audience.
        self.share_groups: list[str] = []
        self.submit_version_calls: list[dict] = []
        self.submit_version_error: Exception | None = None
        self.next_version_number = 2
        self.next_version_state = "proposed"

    def read_html(self, publication_id: str, number: int | None = None) -> Iterator[bytes]:
        chunks = [self.html[i : i + 8] for i in range(0, len(self.html), 8)]
        closed = self.closed

        def _gen():
            try:
                yield from chunks
            finally:
                closed.append(f"{publication_id}/v{number}")

        return _gen()

    def read_source(self, publication_id: str, number: int | None = None):
        return "text/markdown; charset=utf-8", "# Hello"

    def presign_download(self, publication_id: str, number: int | None = None, *, kind: str = "raw") -> str:
        return f"https://signed.example/{publication_id}/v{number}"

    def diff(self, publication_id: str, a: int, b: int, fmt: str = "unified"):
        return "text/plain; charset=utf-8", f"--- v{a}\n+++ v{b}\n"

    def export_markdown(self, publication_id: str, number=None, *, client_key=None):
        return "quarterly-report.md", "text/markdown; charset=utf-8", "# Hello", "original"

    def share_group_ids(self, publication_id: str) -> list[str]:
        return list(self.share_groups)

    def resolve_guest(self, publication_id: str, invitation_id: str, secret: str) -> dict | None:
        return self.guests.get((invitation_id, secret))

    def resolve_guest_session(self, publication_id: str, invitation_id: str) -> dict | None:
        for (inv_id, _secret), guest in self.guests.items():
            if inv_id == invitation_id:
                return guest
        return None

    def reader_urls(self, publication: dict) -> dict:
        return {"url": f"{BASE_URL}/p/{publication['share_id']}"}

    # -- version writes (wave 2 spec §4: guest proposals) -------------
    def submit_version(self, **kwargs) -> dict:
        if self.submit_version_error is not None:
            raise self.submit_version_error
        self.submit_version_calls.append(kwargs)
        return {
            "number": self.next_version_number,
            "state": self.next_version_state,
            "title": kwargs.get("title") or "untitled",
            "author_user_id": (kwargs["actor"] or {}).get("id"),
            "author_guest_id": (kwargs["actor"] or {}).get("guest_id"),
        }

    # -- comment writes ---------------------------------------------
    def open_thread(self, **kwargs) -> dict:
        return {"id": "pct_1", "version_number": kwargs["version_number"]}

    def reply(self, **kwargs) -> dict:
        return {"id": "pcr_1"}

    def resolve(self, **kwargs) -> dict:
        return {"id": kwargs["thread_id"], "resolved": kwargs.get("resolved", True)}

    def delete_thread(self, **kwargs) -> None:
        return None


class _FakeStore:
    bucket = "test-bucket"

    def get_bytes(self, key: str) -> bytes | None:
        return None


class FakeComments:
    def __init__(self, threads: list[dict] | None = None) -> None:
        self.threads = threads or []

    def list_threads(self, publication_id: str, *, version_number: int | None = None) -> list[dict]:
        return list(self.threads)


@pytest.fixture
def publication() -> dict:
    return make_publication()


@pytest.fixture
def reader_state(publication, monkeypatch):
    """Point the reader's three seams at in-memory doubles.

    Patched where they are LOOKED UP (``src.repositories.publications_repo``,
    ``src.artifacts.service.service``) rather than through FastAPI
    dependency overrides: the router resolves both lazily inside the handlers
    and the auth resolver, which is what keeps a PG-only feature from being
    imported on a DuckDB instance — so a dependency override would miss half
    the call sites.
    """
    repo = FakeRepo(publication, [make_version(1)])
    svc = FakeService(repo)
    comments = FakeComments()

    monkeypatch.setattr("src.repositories.publications_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.publication_comments_repo", lambda: comments)
    monkeypatch.setattr("src.artifacts.service.service", lambda: svc)
    return {"repo": repo, "service": svc, "comments": comments, "publication": publication}


@pytest.fixture
def publications_on(monkeypatch):
    """Enable publications on ``HOST`` and give the instance a public URL."""
    config = {
        "enabled": True,
        "host": HOST,
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }
    monkeypatch.setattr("app.instance_config.publications_config", lambda: config)
    monkeypatch.setenv("PUBLIC_URL", MAIN_URL)
    return config


@pytest.fixture
def reader_client(shared_app, publications_on, reader_state, tmp_path, monkeypatch) -> TestClient:
    """A client whose requests look like they arrived on the reader host."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=BASE_URL)


@pytest.fixture
def main_client(shared_app, publications_on, reader_state, tmp_path, monkeypatch) -> TestClient:
    """A client on the MAIN origin, for the handoff half and the 404 proof."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    return TestClient(shared_app, base_url=MAIN_URL)
