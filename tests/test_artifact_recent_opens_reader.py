from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.artifacts.reader_auth import ReaderContext
from src.artifacts import recent_opens
from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
SESSION_COOKIE = {"sb": "cookie", "org": {"k": "session", "iat": 1, "exp": 0}}


def _ctx(
    binding=SESSION_COOKIE, *, user=None, read_only=False, speculative=False, opened_at=datetime.now(UTC)
) -> ReaderContext:
    person = user if user is not None else {"id": "u1", "email": "u1@test.com", "active": True}
    return ReaderContext(
        artifact={"id": "a1", "share_id": "s1", "title": "Plan"},
        actor={"id": "u1", "level": "read"},
        level="read",
        read_only=read_only,
        binding=binding,
        user=person,
        speculative=speculative,
        opened_at=opened_at,
    )


def test_an_interactive_browser_session_records_page_and_review_opens():
    assert recent_opens.reader_open_qualifies(_ctx(), "page") is True
    assert recent_opens.reader_open_qualifies(_ctx(), "review") is True


@pytest.mark.parametrize(
    "binding",
    [
        {"sb": "cookie", "org": {"k": "pat", "jti": "j1"}},
        {"sb": "cookie"},
        {"sb": "cookie", "org": "session"},
        {"sb": "pat", "pjti": "j1"},
        {"sb": "code", "org": {"k": "session"}},
        None,
    ],
    ids=["pat-origin-cookie", "cookie-without-provenance", "malformed-provenance", "pat", "embed-code", "none"],
)
def test_a_reader_without_an_interactive_login_never_records(binding):
    assert recent_opens.reader_open_qualifies(_ctx(binding), "page") is False


@pytest.mark.parametrize("source", ["raw", "data", ""])
def test_only_page_and_review_opens_count(source):
    assert recent_opens.reader_open_qualifies(_ctx(), source) is False


def test_view_as_and_speculative_loads_never_record():
    assert recent_opens.reader_open_qualifies(_ctx(read_only=True), "page") is False
    assert recent_opens.reader_open_qualifies(_ctx(speculative=True), "page") is False


def test_a_deactivated_person_or_an_agent_never_records():
    assert recent_opens.reader_open_qualifies(_ctx(user={"id": "u1", "active": False}), "page") is False
    assert recent_opens.reader_open_qualifies(_ctx(user={"id": "u1", "agent_id": "ag1"}), "page") is False


@pytest.mark.parametrize(
    ("headers", "speculative"),
    [
        ({"sec-purpose": "prefetch"}, True),
        ({"sec-purpose": "prefetch;prerender"}, True),
        ({"purpose": "prefetch"}, True),
        ({"x-moz": "prefetch"}, True),
        ({}, False),
        ({"sec-purpose": ""}, False),
    ],
)
def test_speculative_requests_are_recognised(headers, speculative):
    assert recent_opens.speculative_request(headers) is speculative


def test_a_failing_repository_never_raises(monkeypatch):
    class _Broken:
        def record(self, **_kwargs):
            raise RuntimeError("database is down")

    monkeypatch.setattr(recent_opens, "enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_recent_opens_repo", lambda: _Broken())
    assert recent_opens.record_reader_open(_ctx(), "page") is False


def test_titles_lose_control_characters_and_are_capped():
    assert recent_opens.clean_title("Q3\x1b[31m plan\u202e\nnext") == "Q3 [31m plan next"
    assert len(recent_opens.clean_title("x" * 1000)) == recent_opens.TITLE_MAX


def test_the_document_is_served_when_recording_breaks(reader_client, monkeypatch):
    def _explode(*_args, **_kwargs):
        raise RuntimeError("recording broke")

    monkeypatch.setattr(recent_opens, "reader_open_qualifies", lambda *_a: True)
    monkeypatch.setattr(recent_opens, "record", _explode)
    response = reader_client.get(f"/p/{SHARE}")
    assert response.status_code == 200, response.text


def test_a_space_home_read_is_not_an_open(reader_state, monkeypatch):
    from app.api import artifacts_reader

    calls: list = []
    monkeypatch.setattr(recent_opens, "record_reader_open", lambda ctx, source: calls.append(source))
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **_kw: True, raising=False)
    ctx = ReaderContext(artifact=reader_state["artifact"], actor=None)
    artifacts_reader._record_read(ctx, 1, source="page", recent=False)
    assert calls == []
    artifacts_reader._record_read(ctx, 1, source="page")
    assert calls == ["page"]


def test_a_failed_insert_never_logs_what_was_opened(monkeypatch, caplog):
    import logging

    from sqlalchemy.exc import IntegrityError

    class _Broken:
        def record(self, **_kwargs):
            raise IntegrityError(
                "INSERT INTO artifact_recent_opens",
                {"title": "Confidential acquisition", "uid": "u-secret", "share": "share-secret"},
                Exception("violates foreign key constraint"),
            )

    monkeypatch.setattr(recent_opens, "enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_recent_opens_repo", lambda: _Broken())
    with caplog.at_level(logging.DEBUG):
        stored = recent_opens.record(
            user_id="u-secret",
            artifact_id="a1",
            title="Confidential acquisition",
            share_id="share-secret",
            opened_at=datetime.now(UTC),
        )
    assert stored is False
    assert "IntegrityError" in caplog.text
    for secret in ("Confidential acquisition", "u-secret", "share-secret", "foreign key"):
        assert secret not in caplog.text


def test_a_raw_page_read_is_not_an_open(reader_state, monkeypatch):
    from types import SimpleNamespace

    from starlette.requests import Request

    from app.api import artifacts_reader

    sources: list[str] = []
    monkeypatch.setattr(recent_opens, "record_reader_open", lambda ctx, source: sources.append(source))
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **_kw: True, raising=False)
    monkeypatch.setattr(
        reader_state["service"], "store", SimpleNamespace(iter_bytes=lambda key: iter([b"<p>page</p>"]))
    )
    monkeypatch.setattr(
        artifacts_reader,
        "resolve_page",
        lambda artifact_id, page_id: SimpleNamespace(is_home=False, canonical_id=page_id),
    )
    monkeypatch.setattr(
        artifacts_reader,
        "_reader_page",
        lambda ctx, page_id, number=None: ({"id": page_id}, {"html_key": "k", "number": 1}),
    )
    request = Request(
        {"type": "http", "method": "GET", "path": "/p/s/pages/P1/raw", "headers": [], "query_string": b""}
    )
    ctx = ReaderContext(artifact=reader_state["artifact"], actor=None)
    artifacts_reader._page_response(request, ctx, "P1", None, raw=True)
    assert sources == ["raw"]
    assert recent_opens.reader_open_qualifies(_ctx(), sources[0]) is False


def test_an_open_without_request_timing_is_never_recorded(monkeypatch):
    calls: list[dict] = []

    class _Repo:
        def record(self, **kwargs):
            calls.append(kwargs)
            return True

    monkeypatch.setattr(recent_opens, "enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifact_recent_opens_repo", lambda: _Repo())
    assert recent_opens.record(user_id="u1", artifact_id="a1", title="Plan", share_id=None, opened_at=None) is False
    assert recent_opens.record_reader_open(_ctx(opened_at=None), "page") is False
    assert calls == []
    assert recent_opens.record_reader_open(_ctx(), "page") is True
    assert len(calls) == 1
