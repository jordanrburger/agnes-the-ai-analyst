"""Readership recording — service-level (wave 2 Task 5, spec §3).

Exercises ``PublicationsService.record_read``/``reads_summary`` against
small in-memory fakes rather than the full ``FakePublicationsRepo`` used by
``tests/test_artifacts_api.py``: the surface under test here is the
service's own readership logic (off by default, best-effort, notifies
webhooks on a genuinely new read), not the REST routing/gating that file
already covers. The repository CONTRACT (the 15-minute window itself) is
``tests/db_pg/test_artifact_reads_pg.py``.
"""

from __future__ import annotations

from typing import Any

import pytest

from src.artifacts.errors import NotFound
from src.artifacts.service import PublicationsService


class _FakeRepo:
    def __init__(self, publication: dict) -> None:
        self._pub = publication

    def get(self, publication_id: str) -> dict | None:
        return dict(self._pub) if publication_id == self._pub["id"] else None

    def invitations_for(self, publication_id: str) -> list[dict]:
        return [{"id": "pin_1", "name": "External reviewer"}]


class _FakeReads:
    def __init__(self, *, record_result: bool = True) -> None:
        self.calls: list[dict] = []
        self._record_result = record_result

    def record(self, **kwargs: Any) -> bool:
        self.calls.append(kwargs)
        return self._record_result

    def summary(self, publication_id: str) -> dict:
        return {"readers": 1, "anonymous": 0, "last_read_at": "now", "by_version": {1: 1}}

    def list(self, publication_id: str, *, limit: int = 200) -> list[dict]:
        return [{"id": "ard_1"}]

    def readers(self, publication_id: str, *, limit: int = 200) -> list[dict]:
        return [
            {
                "user_id": "u1",
                "guest_id": None,
                "anonymous": False,
                "opens": 3,
                "last_read_at": "2026-09-22T10:00:00+00:00",
                "version_number": 2,
            },
            {
                "user_id": None,
                "guest_id": "pin_1",
                "anonymous": False,
                "opens": 1,
                "last_read_at": "2026-09-22T09:00:00+00:00",
                "version_number": 1,
            },
            {
                "user_id": None,
                "guest_id": None,
                "anonymous": True,
                "opens": 5,
                "last_read_at": "2026-09-22T08:00:00+00:00",
                "version_number": 2,
            },
            {
                "user_id": "u_gone",
                "guest_id": None,
                "anonymous": False,
                "opens": 1,
                "last_read_at": "2026-09-21T08:00:00+00:00",
                "version_number": 1,
            },
        ]


class _FakeWebhooks:
    def list(self, publication_id: str) -> list[dict]:
        return []


def _service(publication: dict, *, reads: _FakeReads | None = None) -> PublicationsService:
    svc = PublicationsService(
        repo=_FakeRepo(publication),
        comments_repo=None,
        store=None,
        limits={"max_reads_listed": 200},
        config={},
    )
    svc._reads = reads if reads is not None else _FakeReads()
    svc._webhooks = _FakeWebhooks()
    return svc


def _pub(**over: Any) -> dict:
    base = {"id": "pub_1", "readership_enabled": False, "share_id": "s1"}
    base.update(over)
    return base


def test_record_read_is_off_by_default():
    reads = _FakeReads()
    svc = _service(_pub(readership_enabled=False), reads=reads)

    recorded = svc.record_read(publication_id="pub_1", version_number=1, user_id="u1")

    assert recorded is False
    assert reads.calls == []


def test_record_read_records_when_enabled():
    reads = _FakeReads(record_result=True)
    svc = _service(_pub(readership_enabled=True), reads=reads)

    recorded = svc.record_read(publication_id="pub_1", version_number=1, user_id="u1", source="page")

    assert recorded is True
    assert reads.calls == [
        {
            "publication_id": "pub_1",
            "version_number": 1,
            "user_id": "u1",
            "guest_id": None,
            "anonymous": False,
            "source": "page",
            "window_s": 900,
        }
    ]


def test_record_read_of_a_duplicate_in_the_window_does_not_notify(monkeypatch):
    """The repo already answers ``False`` for a duplicate; the service must
    not fan out a "read" webhook notification for a no-op."""
    reads = _FakeReads(record_result=False)
    svc = _service(_pub(readership_enabled=True), reads=reads)
    notified: list[str] = []
    monkeypatch.setattr(svc, "notify_changed", lambda pub_id, kind: notified.append(kind))

    recorded = svc.record_read(publication_id="pub_1", version_number=1, user_id="u1")

    assert recorded is False
    assert notified == []


def test_record_read_of_a_new_read_notifies_the_read_kind(monkeypatch):
    reads = _FakeReads(record_result=True)
    svc = _service(_pub(readership_enabled=True), reads=reads)
    notified: list[str] = []
    monkeypatch.setattr(svc, "notify_changed", lambda pub_id, kind: notified.append(kind))

    svc.record_read(publication_id="pub_1", version_number=1, user_id="u1")

    assert notified == ["read"]


def test_record_read_is_anonymous_for_a_caller_with_no_identity():
    reads = _FakeReads()
    svc = _service(_pub(readership_enabled=True), reads=reads)

    svc.record_read(publication_id="pub_1", version_number=1, anonymous=True, source="raw")

    assert reads.calls[0]["user_id"] is None
    assert reads.calls[0]["guest_id"] is None
    assert reads.calls[0]["anonymous"] is True
    assert reads.calls[0]["source"] == "raw"


def test_record_read_swallows_repository_failures(monkeypatch):
    """Best-effort: a readership-recording failure must never surface as an
    exception on the document-serving path riding it."""

    class _BoomReads(_FakeReads):
        def record(self, **kwargs: Any) -> bool:
            raise RuntimeError("boom")

    svc = _service(_pub(readership_enabled=True), reads=_BoomReads())

    assert svc.record_read(publication_id="pub_1", version_number=1, user_id="u1") is False


def test_reads_summary_requires_an_existing_publication():
    svc = _service(_pub())

    with pytest.raises(NotFound):
        svc.reads_summary("nonexistent")


def test_reads_summary_shape():
    svc = _service(_pub(readership_enabled=True))

    result = svc.reads_summary("pub_1")

    assert result["summary"]["readers"] == 1
    assert result["recent"] == [{"id": "ard_1"}]


def test_reads_summary_names_each_reader(monkeypatch):
    """Access analytics lists people, not ids: a user by name and email, a
    guest by the name on their invitation, a public-link visitor as
    "Anonymous" — and a user who no longer exists by their id rather than
    a blank row."""

    class _Users:
        def get_by_id(self, user_id: str) -> dict | None:
            return {"u1": {"id": "u1", "name": "Ada Lovelace", "email": "ada@example.com"}}.get(user_id)

    monkeypatch.setattr("src.repositories.users_repo", lambda: _Users())
    svc = _service(_pub(readership_enabled=True))

    readers = svc.reads_summary("pub_1")["readers"]

    assert [(r["kind"], r["name"], r["email"]) for r in readers] == [
        ("user", "Ada Lovelace", "ada@example.com"),
        ("guest", "External reviewer", None),
        ("anonymous", "Anonymous", None),
        ("user", "u_gone", None),
    ]
    assert readers[0]["opens"] == 3 and readers[0]["version_number"] == 2
    assert readers[0]["last_read_at"] == "2026-09-22T10:00:00+00:00"
