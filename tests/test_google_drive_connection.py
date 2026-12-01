from __future__ import annotations

import importlib.util
import json

import pytest

from connectors.google_drive.loader import (
    SERVICE_ACCOUNT_TOKEN_URI,
    ServiceAccountInvalid,
    google_drive_dependencies,
    parse_service_account,
)
from src.collection_sources import collection_sources_from_connections
from src.connection_specs import validate_connection_config

PRIVATE_KEY = "-----BEGIN PRIVATE KEY-----\nsupersecretmaterial\n-----END PRIVATE KEY-----\n"


def _key(**overrides) -> str:
    key = {
        "type": "service_account",
        "client_email": "reader@project.iam.gserviceaccount.com",
        "private_key": PRIVATE_KEY,
        "token_uri": SERVICE_ACCOUNT_TOKEN_URI,
    }
    return json.dumps({**key, **overrides})


def test_service_account_key_is_pinned_to_googles_token_endpoint_without_echoing_it_and_a_missing_package_names_what_to_install(
    monkeypatch,
):
    assert parse_service_account(_key())["client_email"].startswith("reader@")
    for raw in (
        _key(token_uri="https://oauth2.googleapis.com/token/"),
        _key(token_uri="https://evil.example.com/token"),
        _key(type="authorized_user"),
        _key(private_key=""),
        "{not json" + PRIVATE_KEY,
    ):
        with pytest.raises(ServiceAccountInvalid) as caught:
            parse_service_account(raw)
        assert "supersecretmaterial" not in str(caught.value)
        assert "evil.example.com" not in str(caught.value)

    real = importlib.util.find_spec

    def without_client(name, *args, **kwargs):
        if name == "googleapiclient":
            return None
        if name == "google.oauth2":
            raise ModuleNotFoundError(name)
        return real(name, *args, **kwargs)

    monkeypatch.setattr(importlib.util, "find_spec", without_client)
    available, message = google_drive_dependencies()
    assert not available
    assert "agnes[server]" in message and "googleapiclient" in message and "google.oauth2" in message


def test_drive_config_is_validated_normalized_and_names_its_collection_for_the_source_label():
    base = {"folder_id": "1AbC_dEf-123", "collection_id": "col_1"}
    assert validate_connection_config("google_drive", {**base, "sync": {"last_run_at": "x"}}) == {
        **base,
        "recursive": False,
    }
    for bad in (
        {**base, "folder_id": "x' or name contains 'y"},
        {**base, "schedule": "every 5m"},
        {**base, "schedule": "on_change"},
        {**base, "recursive": "yes"},
        {**base, "scopes": []},
        {**base, "private_key": PRIVATE_KEY},
    ):
        with pytest.raises(ValueError):
            validate_connection_config("google_drive", bad)
    assert validate_connection_config("google_drive", {**base, "schedule": "manual"})["schedule"] == "manual"

    described = collection_sources_from_connections(
        [{"id": "c1", "name": "Handbook", "source_type": "google_drive", "config": {**base, "folder_name": "HR"}}]
    )
    assert described["col_1"]["label"] == "Google Drive · Handbook · HR"


class _Request:
    def __init__(self, result):
        self.result = result

    def execute(self, num_retries=0):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class _Files:
    def __init__(self, pages, exports, folder=None):
        self.folder = folder or {"id": "root1", "mimeType": "application/vnd.google-apps.folder"}
        self.pages = list(pages)
        self.exports = exports
        self.listed = []

    def get(self, **kwargs):
        return _Request(self.folder)

    def list(self, **kwargs):
        self.listed.append((kwargs["q"], kwargs["pageToken"], kwargs["corpora"], kwargs.get("driveId")))
        return _Request(self.pages.pop(0))

    def export(self, fileId, mimeType):
        return _Request(self.exports[fileId])


class _Service:
    def __init__(self, files):
        self._files = files

    def files(self):
        return self._files


def _doc(doc_id, name):
    return {
        "id": doc_id,
        "name": name,
        "mimeType": "application/vnd.google-apps.document",
        "modifiedTime": "2026-11-20T10:00:00Z",
    }


def test_loader_pages_the_folder_exports_each_doc_keeps_unreadable_ones_empty_and_refuses_an_incomplete_listing(
    monkeypatch,
):
    from googleapiclient.errors import HttpError

    from connectors.google_drive import loader as drive

    folder = {"id": "sub1", "name": "Sub", "mimeType": "application/vnd.google-apps.folder"}
    files = _Files(
        [
            {"files": [_doc("d1", "One"), folder], "nextPageToken": "t2"},
            {"files": [_doc("d2", "Two"), {"id": "x", "mimeType": "application/pdf"}]},
            {"files": [_doc("d3", "Three")]},
        ],
        {
            "d1": b"text one",
            "d2": HttpError(type("Resp", (), {"status": 403, "reason": "forbidden"})(), b"{}"),
            "d3": "text three",
        },
    )
    monkeypatch.setattr(drive, "build_credentials", lambda info: object())
    monkeypatch.setattr(drive, "build_drive_service", lambda credentials: _Service(files))

    loader = drive.DriveFolderLoader({}, "root1", recursive=True)
    pages = list(loader.lazy_load())
    assert [(p.metadata["source"], p.metadata["title"], p.page_content) for p in pages] == [
        ("https://docs.google.com/document/d/d1", "One", "text one"),
        ("https://docs.google.com/document/d/d2", "Two", ""),
        ("https://docs.google.com/document/d/d3", "Three", "text three"),
    ]
    assert [token for _, token, _, _ in files.listed] == [None, "t2", None]
    assert {(corpora, drive) for _, _, corpora, drive in files.listed} == {("user", None)}
    assert len(loader.unreadable) == 1 and loader.unreadable[0].startswith("Two: ")

    shared = _Files(
        [{"files": []}],
        {},
        {"id": "root1", "mimeType": "application/vnd.google-apps.folder", "driveId": "drv1"},
    )
    monkeypatch.setattr(drive, "build_drive_service", lambda credentials: _Service(shared))
    assert list(drive.DriveFolderLoader({}, "root1").lazy_load()) == []
    assert [(corpora, drive_id) for _, _, corpora, drive_id in shared.listed] == [("drive", "drv1")]

    not_a_folder = _Files([], {}, {"id": "root1", "mimeType": "application/vnd.google-apps.document"})
    monkeypatch.setattr(drive, "build_drive_service", lambda credentials: _Service(not_a_folder))
    with pytest.raises(drive.DriveFolderInvalid):
        list(drive.DriveFolderLoader({}, "root1").lazy_load())

    incomplete = _Files([{"files": [_doc("d1", "One")], "incompleteSearch": True}], {})
    monkeypatch.setattr(drive, "build_drive_service", lambda credentials: _Service(incomplete))
    with pytest.raises(drive.DriveListingIncomplete):
        list(drive.DriveFolderLoader({}, "root1").lazy_load())
