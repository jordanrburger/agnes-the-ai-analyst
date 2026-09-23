"""A read is counted only once the document object was actually fetched.

PR #2744 review: readership used to be recorded before the object stream was
opened, so a version whose blob had gone missing still counted as a read (and
fired the readership webhook) while the reader got a broken response.
"""

from __future__ import annotations

import pytest

from tests.artifacts import reader_fixtures as _fx

publication = _fx.publication
publications_on = _fx.publications_on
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
    def _missing(publication_id, number=None):
        def _gen():
            raise KeyError(f"publications/{publication_id}/v{number}/index.html")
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
    readership rows carry no version foreign key — while its frame 404s."""
    response = reader_client.get(f"/p/{SHARE}/review?v=99")
    assert response.status_code == 404
    assert reads == []


def test_the_review_page_does_not_record_a_hidden_proposal(reader_client, reader_state, reads):
    from tests.artifacts.reader_fixtures import make_version

    reader_state["repo"].versions.append(make_version(2, state="proposed", author_user_id="someone-else"))
    response = reader_client.get(f"/p/{SHARE}/review?v=2")
    assert response.status_code == 404
    assert reads == []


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

    def _no_object(publication_id, number=None, *, kind="raw"):
        raise NotFound("the stored document is missing from the object store")

    monkeypatch.setattr(reader_state["service"], "presign_download", _no_object)
    response = reader_client.get(f"/p/{SHARE}/raw?download=1", follow_redirects=False)
    assert response.status_code == 404
    assert reads == []
