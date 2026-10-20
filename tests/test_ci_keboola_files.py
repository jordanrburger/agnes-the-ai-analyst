from __future__ import annotations

import urllib.parse

import pytest

from scripts.ci import keboola_files
from scripts.ci import test_results_upload as upload


class RecordingStorage(upload.Storage):
    def __init__(self, refuse_permanent: bool = False, listed=None) -> None:
        super().__init__("https://connection.example.keboola.com", "t", 60)
        self.refuse_permanent = refuse_permanent
        self.listed = [] if listed is None else listed
        self.requests: list[tuple[str, str, bytes | None, str | None]] = []

    def request(self, label, url, *, data=None, headers=None, retries=None, method=None):
        self.requests.append((label, url, data, method))
        if label == "files/prepare":
            if self.refuse_permanent and b"isPermanent" in (data or b""):
                raise upload.UploadError("files/prepare: HTTP 403", 403)
            return {
                "id": 7,
                "provider": "gcp",
                "gcsUploadParams": {"bucket": "b", "key": "k", "access_token": "x"},
            }
        if label == "files list":
            return self.listed
        return {}


def test_prune_keeps_the_newest_and_selects_the_rest():
    files = [{"id": i, "created": f"2026-10-0{i}T00:00:00+0000", "tags": []} for i in range(1, 6)]
    doomed = keboola_files.select_for_pruning(files, 2)
    assert [item["id"] for item in doomed] == [3, 2, 1]
    assert keboola_files.select_for_pruning(files, 10) == []


def test_prune_drops_a_duplicate_daily_sample_and_keeps_the_first():
    files = [
        {"id": 1, "tags": ["daily-sample-2026-10-19"]},
        {"id": 2, "tags": ["daily-sample-2026-10-20"]},
        {"id": 3, "tags": ["daily-sample-2026-10-20"]},
        {"id": 4, "tags": []},
    ]
    doomed = keboola_files.select_for_pruning(files, 10, "daily-sample-")
    assert [item["id"] for item in doomed] == [3]


def test_list_keeps_only_files_carrying_every_tag():
    storage = RecordingStorage(
        listed=[
            {"id": 1, "tags": ["agnes-ci", "collected-tests"]},
            {"id": 2, "tags": ["agnes-ci", "coverage-map"]},
        ]
    )
    assert [item["id"] for item in keboola_files.list_files(storage, ["agnes-ci", "collected-tests"])] == [1]


def test_list_refuses_a_response_that_is_not_an_array():
    storage = RecordingStorage(listed={"error": "x"})
    with pytest.raises(upload.UploadError):
        keboola_files.list_files(storage, ["agnes-ci"])


def test_list_query_carries_every_tag_and_paging():
    query = urllib.parse.parse_qs(keboola_files.tag_query(["agnes-ci", "coverage-map"], 100, 200))
    assert query["tags[]"] == ["agnes-ci", "coverage-map"]
    assert query["limit"] == ["100"] and query["offset"] == ["200"]


def test_upload_prepare_sets_tags_and_permanence(tmp_path):
    path = tmp_path / "map.gz"
    path.write_bytes(b"x")
    storage = RecordingStorage()
    keboola_files.upload(storage, path, ["agnes-ci", "coverage-map"], True, "")
    prepare = urllib.parse.parse_qs(next(r[2] for r in storage.requests if r[0] == "files/prepare").decode())
    assert prepare["tags[]"] == ["agnes-ci", "coverage-map"]
    assert prepare["isPermanent"] == ["1"]


def test_refused_permanence_degrades_to_a_plain_upload(tmp_path, capsys):
    path = tmp_path / "map.gz"
    path.write_bytes(b"x")
    storage = RecordingStorage(refuse_permanent=True)
    keboola_files.upload(storage, path, ["agnes-ci"], True, "")
    prepares = [r[2] for r in storage.requests if r[0] == "files/prepare"]
    assert len(prepares) == 2 and b"isPermanent" not in prepares[1]
    assert "permanent=false" in capsys.readouterr().out


def test_delete_uses_the_delete_verb():
    storage = RecordingStorage()
    keboola_files.delete_file(storage, "12")
    assert storage.requests[-1][3] == "DELETE"
    assert storage.requests[-1][1].endswith("/files/12")


def test_once_tag_skips_when_a_file_exists(tmp_path):
    path = tmp_path / "a.gz"
    path.write_bytes(b"x")
    storage = RecordingStorage(listed=[{"id": 1, "tags": ["agnes-ci", "daily-sample-2026-10-20"]}])
    keboola_files.upload(storage, path, ["agnes-ci"], True, "daily-sample-2026-10-20")
    listed = next(r[1] for r in storage.requests if r[0] == "files list")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(listed).query)["tags[]"] == ["daily-sample-2026-10-20"]
    assert not any(r[0] == "files/prepare" for r in storage.requests)
