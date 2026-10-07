from __future__ import annotations

import pytest

from app.services import folder_reindex_notify as notify
from connectors.sharepoint.folder_reindex import FolderReindexFailed, ReindexFailure

PAYLOAD = {
    "collection_id": "col1",
    "folder_item_id": "01AUR",
    "rel_path": "Projects/Aurora Data",
    "requested_by": "u1",
    "notify_user_id": "u2",
}


@pytest.fixture
def published(monkeypatch):
    sent: list = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: sent.append((user, payload)))

    class _Corpora:
        def get(self, collection_id):
            return {"id": collection_id, "slug": "deals"}

    monkeypatch.setattr("src.repositories.file_corpora_repo", lambda: _Corpora())
    return sent


def test_a_finished_reindex_tells_the_person_who_started_it_what_changed(published):
    result = {"files_indexed": 2, "files_removed": 1, "files_unchanged": 5, "files_failed": 0}

    notify.notify_folder_reindex_finished(PAYLOAD, result=result, failure=None)

    ((user, payload),) = published
    assert user == "u2"
    assert payload["kind"] == "folder_reindex"
    assert payload["title"] == "Folder “Projects/Aurora Data” is up to date"
    assert payload["body"] == "2 new or changed, 1 removed, 5 unchanged, 0 failed."
    assert payload["url"] == "/library/deals?q=Projects/Aurora%20Data"
    assert payload["event_key"].startswith("folder_reindex:01AUR:")
    assert (payload["target_type"], payload["target_id"]) == ("collection", "col1")


@pytest.mark.parametrize("failure", [*ReindexFailure, None])
def test_a_failed_reindex_says_why_in_plain_words(published, failure):
    notify.notify_folder_reindex_finished(PAYLOAD, result=None, failure=failure)

    ((_user, payload),) = published
    assert payload["title"] == "Reindexing “Projects/Aurora Data” failed"
    assert payload["body"] and "_" not in payload["body"]


def test_a_notification_that_cannot_be_sent_never_fails_the_job(monkeypatch):
    def _boom(user, payload):
        raise RuntimeError("inbox down")

    monkeypatch.setattr("app.notifications.publish_notification", _boom)
    notify.notify_folder_reindex_finished(PAYLOAD, result={}, failure=None)


@pytest.fixture
def handler(monkeypatch):
    calls: list = []
    monkeypatch.setattr("app.instance_config.feature_enabled", lambda *a, **k: True)
    monkeypatch.setattr(
        "app.services.folder_reindex_notify.notify_folder_reindex_finished",
        lambda payload, *, result, failure: calls.append((result, failure)),
    )
    from app.worker import kinds

    return kinds._run_sharepoint_folder_reindex, calls


def test_the_worker_notifies_on_success(handler, monkeypatch):
    run, calls = handler
    monkeypatch.setattr(
        "connectors.sharepoint.folder_reindex.run_folder_reindex", lambda payload, *, can_access: {"ok": 1}
    )
    assert run(PAYLOAD) == {"ok": 1}
    assert calls == [({"ok": 1}, None)]


@pytest.mark.parametrize(
    ("error", "failure"),
    [(FolderReindexFailed(ReindexFailure.FOLDER_MOVED), ReindexFailure.FOLDER_MOVED), (RuntimeError("x"), None)],
)
def test_the_worker_notifies_on_failure_and_still_fails_the_job(handler, monkeypatch, error, failure):
    run, calls = handler

    def _raise(payload, *, can_access):
        raise error

    monkeypatch.setattr("connectors.sharepoint.folder_reindex.run_folder_reindex", _raise)
    with pytest.raises(type(error)):
        run(PAYLOAD)
    assert calls == [(None, failure)]


def test_the_inbox_names_why_the_reader_got_it():
    from app.notifications import inbox_reason

    assert inbox_reason("folder_reindex") == "You asked to reindex this folder"
