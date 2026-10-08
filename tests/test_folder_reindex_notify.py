from __future__ import annotations

import pytest

from app.services import folder_reindex_notify as notify
from connectors.sharepoint.folder_reindex import FOLDER_REINDEX_JOB_KIND, ReindexFailure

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


def test_a_reindex_with_failed_files_does_not_claim_the_folder_is_up_to_date(published):
    result = {"files_indexed": 2, "files_removed": 0, "files_unchanged": 5, "files_failed": 3}

    notify.notify_folder_reindex_finished(PAYLOAD, result=result, failure=None)

    ((_user, payload),) = published
    assert payload["title"] == "Folder “Projects/Aurora Data” reindexed, 3 file(s) could not be read"


@pytest.fixture
def job_rows(monkeypatch):
    rows: dict = {}

    class _Jobs:
        def get(self, job_id):
            return rows.get(job_id)

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: _Jobs())
    return rows


@pytest.fixture
def finished(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        notify, "notify_folder_reindex_finished", lambda payload, *, result, failure: calls.append((result, failure))
    )
    return calls


@pytest.mark.parametrize(
    ("error", "failure"),
    [(None, None), ("folder_moved", ReindexFailure.FOLDER_MOVED), ("lease expired after max attempts", None)],
)
def test_a_finished_job_notifies_with_its_result_or_its_reason(job_rows, finished, error, failure):
    job_rows["job_1"] = {"payload_json": PAYLOAD}

    notify.notify_folder_reindex_job("job_1", FOLDER_REINDEX_JOB_KIND, result={"ok": 1}, error=error)

    assert finished == [({"ok": 1}, None)] if error is None else [(None, failure)]


def test_another_kind_or_a_job_without_a_requester_is_not_notified(job_rows, finished):
    job_rows["job_1"] = {"payload_json": {**PAYLOAD, "notify_user_id": None}}

    notify.notify_folder_reindex_job("job_1", "corpus-extraction", result={}, error=None)
    notify.notify_folder_reindex_job("job_1", FOLDER_REINDEX_JOB_KIND, result={}, error=None)

    assert finished == []


def test_the_inbox_names_why_the_reader_got_it():
    from app.notifications import inbox_reason

    assert inbox_reason("folder_reindex") == "You asked to reindex this folder"
