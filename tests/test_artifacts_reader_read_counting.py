"""A read is counted only once the document object was actually fetched.

PR #2744 review: readership used to be recorded before the object stream was
opened, so a version whose blob had gone missing still counted as a read (and
fired the readership webhook) while the reader got a broken response.
"""

from __future__ import annotations

import pytest

from tests.artifacts import reader_fixtures as _fx

artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client

SHARE = "sharE1"
DOCUMENT_PATHS = [f"/p/{SHARE}", f"/p/{SHARE}/raw", f"/p/{SHARE}/v/1", f"/p/{SHARE}/review/frame"]


@pytest.fixture
def reads(reader_state, monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(reader_state["service"], "record_read", lambda **kw: calls.append(kw) or True, raising=False)
    return calls


@pytest.fixture
def missing_blob(reader_state, monkeypatch):
    def _missing(artifact_id, number=None):
        def _gen():
            raise KeyError(f"artifacts/{artifact_id}/v{number}/index.html")
            yield b""  # pragma: no cover - makes this a generator

        return _gen()

    monkeypatch.setattr(reader_state["service"], "read_html", _missing)


@pytest.mark.parametrize("path", DOCUMENT_PATHS)
def test_a_successful_fetch_records_one_read(reader_client, reads, path):
    response = reader_client.get(path)
    assert response.status_code == 200, response.text
    assert len(reads) == 1
    assert reads[0]["version_number"] == 1


@pytest.mark.parametrize("path", DOCUMENT_PATHS)
def test_a_missing_object_is_not_a_read(reader_client, reads, missing_blob, path):
    response = reader_client.get(path)
    assert response.status_code == 404
    assert reads == []


def test_the_review_page_records_a_read_of_a_visible_version(reader_client, reads):
    response = reader_client.get(f"/p/{SHARE}/review?v=1")
    assert response.status_code == 200, response.text
    assert [r["version_number"] for r in reads] == [1]


def test_the_review_page_does_not_record_a_nonexistent_version(reader_client, reads):
    """Ninth review: ``/review?v=N`` used to record a read for any integer —
    readership rows carry no version foreign key — while its frame 404s.
    Since #2983 a version that is not there sends the reader to the head's
    review page instead (a saved comment link outlives its version); still
    no read is recorded for the number asked for."""
    response = reader_client.get(f"/p/{SHARE}/review?v=99", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/p/{SHARE}/review"
    assert reads == []


def test_the_review_page_does_not_record_a_hidden_proposal(reader_client, reader_state, reads):
    """A hidden proposal's ``?v=N`` gets the SAME stale-link fallback as a
    deleted or never-existing version — the redirect lands on the head's
    page the viewer can already open — and is indistinguishable from it:
    same status, same Location, same body, so the response reveals nothing
    about the proposal's existence (review round 8)."""
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2, state="proposed", author_user_id="someone-else"))
    hidden = reader_client.get(f"/p/{SHARE}/review?v=2", follow_redirects=False)
    missing = reader_client.get(f"/p/{SHARE}/review?v=99", follow_redirects=False)
    assert hidden.status_code == 302 == missing.status_code
    assert hidden.headers["location"] == f"/p/{SHARE}/review" == missing.headers["location"]
    assert hidden.content == missing.content
    varying = ("date", "set-cookie", "x-request-id")
    assert {k: v for k, v in hidden.headers.items() if k.lower() not in varying} == {
        k: v for k, v in missing.headers.items() if k.lower() not in varying
    }
    assert reads == []


def test_a_comment_link_to_a_deleted_version_lands_on_the_head_review_page(reader_client, reader_state, reads):
    """A comment's link used to be ``/review?v=N#rv-thread-<id>`` (the
    version it was made on; it is now the head's page); an Editor may later
    delete that version — only OPEN PASSAGE comments pin one — and such a
    saved link used to 404 although the thread is still listed. The reader
    host now redirects a stale ``?v=N`` to the head's review page (no ``v``);
    browsers carry the ``#rv-thread-…`` fragment across a redirect whose
    Location has none, so the thread is still focused. A live version keeps
    its own page."""
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2))
    reader_state["artifact"]["head_version"] = 2
    gone = reader_client.get(f"/p/{SHARE}/review?v=7", follow_redirects=False)
    assert gone.status_code == 302 and gone.headers["location"] == f"/p/{SHARE}/review"
    assert reads == []
    live = reader_client.get(f"/p/{SHARE}/review?v=1", follow_redirects=False)
    assert live.status_code == 200
    assert [r["version_number"] for r in reads] == [1]


def test_the_primed_stream_still_closes_the_store_iterator(reader_client, reader_state):
    response = reader_client.get(f"/p/{SHARE}")
    assert response.status_code == 200
    assert "Hello world" in response.text
    assert reader_state["service"].closed == ["pub_1/v1"]


def test_a_download_redirect_records_one_read(reader_client, reads):
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)
    assert response.status_code == 302
    assert [(r["version_number"], r["source"]) for r in reads] == [(1, "raw")]


def test_a_failed_download_presign_is_not_a_read(reader_client, reader_state, reads, monkeypatch):
    """Eleventh review: ``/raw?download=1`` recorded the read before asking
    the store for a presigned URL, so a failed presign still counted (and
    fired the readership webhook) while the reader got no redirect."""
    from src.artifacts.errors import NotFound

    def _no_object(artifact_id, number=None, *, kind="raw"):
        raise NotFound("the stored document is missing from the object store")

    monkeypatch.setattr(reader_state["service"], "presign_download", _no_object)
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)
    assert response.status_code == 404
    assert reads == []


@pytest.fixture
def stream_mode(monkeypatch):
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: "stream" if path == ("artifacts", "download_mode") else default,
    )


def test_stream_download_serves_an_attachment_and_records_one_read(reader_client, reads, stream_mode):
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)
    assert response.status_code == 200
    assert "Hello world" in response.text
    assert response.headers["content-disposition"].startswith('attachment; filename="')
    assert response.headers["content-disposition"].endswith('-v1.html"')
    assert [(r["version_number"], r["source"]) for r in reads] == [(1, "raw")]


def test_stream_download_runs_under_the_stream_semaphore(reader_client, reads, stream_mode, monkeypatch):
    import asyncio

    from app.api import artifacts_reader

    acquired: list[int] = []

    class _Counting(asyncio.Semaphore):
        async def acquire(self):
            acquired.append(1)
            return await super().acquire()

    monkeypatch.setattr(artifacts_reader, "_stream_semaphore", lambda: _Counting(1))
    assert reader_client.get(f"/p/{SHARE}/raw?download=1").status_code == 200
    assert acquired == [1]


def test_stream_download_of_a_missing_object_is_not_a_read(reader_client, reads, missing_blob, stream_mode):
    response = reader_client.get(f"/p/{SHARE}/raw?download=1")
    assert response.status_code == 404
    assert reads == []


def test_download_from_a_store_that_cannot_presign_streams_under_the_default_mode(
    reader_client, reader_state, reads, tmp_path
):
    from src.artifacts.store_local import LocalDiskObjectStore

    reader_state["service"].store = LocalDiskObjectStore(tmp_path / "blobs")
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)

    assert response.status_code == 200
    assert response.headers["content-disposition"].startswith("attachment;")
    assert len(reads) == 1


def test_download_mode_resolution(monkeypatch):
    from app import instance_config

    def _set(value):
        monkeypatch.setattr(
            instance_config, "get_value", lambda *path, default=None: value if path[-1] == "download_mode" else default
        )

    _set(None)
    assert instance_config.effective_download_mode() == "redirect"
    _set("stream")
    assert instance_config.effective_download_mode() == "stream"
    _set("bogus")
    assert instance_config.effective_download_mode() == "redirect"
    _set("redirect")
    assert instance_config.effective_download_mode(type("Store", (), {"can_presign": False})()) == "stream"
    assert instance_config.effective_download_mode(type("Store", (), {"can_presign": True})()) == "redirect"


@pytest.mark.parametrize(
    "value,ok", [("redirect", True), ("stream", True), ("proxy", False), (1, False), (None, False)]
)
def test_admin_validation_of_download_mode(value, ok):
    from fastapi import HTTPException

    from app.api.admin import _validate_artifacts_section

    sections = {"artifacts": {"download_mode": value}}
    if ok:
        _validate_artifacts_section(sections)
    else:
        with pytest.raises(HTTPException) as exc:
            _validate_artifacts_section(sections)
        assert exc.value.status_code == 422
