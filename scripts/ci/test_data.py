from __future__ import annotations

import csv
import gzip
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.ci.test_results_upload import (
    CHANGED_FILE_COLUMNS,
    FILE_RUN_COLUMNS,
    RESULT_COLUMNS,
    RUN_COLUMNS,
    Storage,
    UploadError,
)

TABLE_COLUMNS = {
    "test_results": RESULT_COLUMNS,
    "changed_files": CHANGED_FILE_COLUMNS,
    "test_runs": RUN_COLUMNS,
    "test_files_run": FILE_RUN_COLUMNS,
}
GCS_API = "https://storage.googleapis.com/storage/v1/b"
CONFIG_NAMES = (
    ("KEBOOLA_STORAGE_TOKEN", "KEBOOLA_CI_TEST_RESULTS_STORAGE_TOKEN"),
    ("KEBOOLA_API_URL", "KEBOOLA_CI_TEST_RESULTS_API_URL"),
    ("KEBOOLA_BUCKET", "KEBOOLA_CI_TEST_RESULTS_BUCKET"),
)


class Source:
    def rows(self, table: str, since: datetime) -> Iterator[dict[str, str]]:
        raise NotImplementedError


def missing_config(env: dict[str, str]) -> list[str]:
    return [secret_name for variable, secret_name in CONFIG_NAMES if not env.get(variable)]


def parse_rows(text: str, columns: list[str]) -> Iterator[dict[str, str]]:
    for index, record in enumerate(csv.reader(io.StringIO(text, newline=""))):
        if not record or (index == 0 and record == columns):
            continue
        yield dict(zip(columns, record, strict=False))


def recorded_since(row: dict[str, str], since: datetime) -> bool:
    stamp = row.get("recorded_at", "")
    if not stamp:
        return True
    try:
        parsed = datetime.fromisoformat(stamp)
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed >= since


class DirectorySource(Source):
    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def rows(self, table: str, since: datetime) -> Iterator[dict[str, str]]:
        path = self.directory / f"{table}.csv"
        if not path.is_file():
            return
        for row in parse_rows(path.read_text(encoding="utf-8"), TABLE_COLUMNS[table]):
            if recorded_since(row, since):
                yield row


def export_bucket(described: dict, url: str) -> str:
    declared = (described.get("gcsPath") or {}).get("bucket")
    if declared:
        return str(declared)
    parsed = urllib.parse.urlparse(url)
    if parsed.hostname == "storage.googleapis.com":
        return parsed.path.lstrip("/").split("/", 1)[0]
    suffix = ".storage.googleapis.com"
    if parsed.hostname and parsed.hostname.endswith(suffix):
        return parsed.hostname[: -len(suffix)]
    return ""


def slice_requests(table: str, manifest: bytes, token: str, bucket: str) -> list[tuple[str, dict[str, str]]]:
    requests: list[tuple[str, dict[str, str]]] = []
    for entry in json.loads(manifest).get("entries", []):
        location = urllib.parse.urlparse(entry["url"])
        if location.scheme == "gs":
            if not token:
                raise UploadError(f"export {table}: a gs:// slice needs the file's access token")
            bucket = bucket or location.netloc
            if location.netloc != bucket:
                raise UploadError(f"export {table}: a slice names a bucket other than the export's")
            api = f"{GCS_API}/{urllib.parse.quote(location.netloc, safe='')}/o/"
            media = f"{api}{urllib.parse.quote(location.path.lstrip('/'), safe='')}?alt=media"
            requests.append((media, {"Authorization": f"Bearer {token}"}))
        elif location.scheme == "https":
            requests.append((entry["url"], {}))
        else:
            raise UploadError(f"export {table}: slice scheme '{location.scheme}' is not supported")
    return requests


class KeboolaSource(Source):
    def __init__(self, api_url: str, token: str, bucket: str, timeout_s: int) -> None:
        self.storage = Storage(api_url, token, timeout_s)
        self.bucket = bucket

    def fetch(self, label: str, url: str, headers: dict[str, str]) -> bytes:
        for attempt in range(4):
            remaining = self.storage.deadline - time.monotonic()
            if remaining <= 0:
                raise UploadError(f"{label}: out of time")
            try:
                request = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(request, timeout=min(120, remaining)) as response:
                    return response.read()
            except urllib.error.HTTPError as error:
                if error.code == 404:
                    raise UploadError(f"{label}: HTTP 404", 404) from None
                if error.code not in (408, 429) and error.code < 500:
                    raise UploadError(f"{label}: HTTP {error.code}", error.code) from None
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            time.sleep(2)
        raise UploadError(f"{label}: transport failure")

    def export(self, table: str, columns: list[str], since: datetime) -> dict:
        days = max(1, (datetime.now(UTC) - since).days + 1)
        fields = [("gzip", "1"), ("changedSince", f"-{days} days"), ("columns", ",".join(columns))]
        job = self.storage.request(
            f"export {table}",
            self.storage.path("tables", f"{self.bucket}.{table}", "export-async"),
            data=self.storage.form(fields),
            headers=self.storage.auth(),
            retries=0,
        )
        job = self.storage.finish_job(job)
        file_id = ((job.get("results") or {}).get("file") or {}).get("id")
        if not file_id:
            raise UploadError(f"export {table}: no file in the job result")
        return self.storage.request(
            f"file {file_id}",
            self.storage.path("files", str(file_id)) + "?federationToken=1",
            headers=self.storage.auth(),
        )

    def download(self, table: str, described: dict) -> Iterator[bytes]:
        url = described.get("url")
        if not url:
            raise UploadError(f"export {table}: the file detail has no url")
        token = (described.get("gcsCredentials") or {}).get("access_token", "")
        bucket = export_bucket(described, url)
        first = self.fetch(f"download {table}", url, {})
        if not described.get("isSliced"):
            yield first
            return
        for slice_url, headers in slice_requests(table, first, token, bucket):
            yield self.fetch(f"download {table}", slice_url, headers)

    def rows(self, table: str, since: datetime) -> Iterator[dict[str, str]]:
        columns = TABLE_COLUMNS[table]
        if not self.storage.exists(f"table {table}", "tables", f"{self.bucket}.{table}"):
            return
        for blob in self.download(table, self.export(table, columns, since)):
            text = gzip.decompress(blob).decode("utf-8") if blob[:2] == b"\x1f\x8b" else blob.decode("utf-8")
            for row in parse_rows(text, columns):
                if recorded_since(row, since):
                    yield row


def open_source(directory: Path | None, timeout_s: int, env: dict[str, str] | None = None) -> Source | None:
    if directory is not None:
        return DirectorySource(directory)
    env = dict(os.environ) if env is None else env
    missing = missing_config(env)
    if missing:
        print(f"::notice::CI test data not read, Keboola is not configured: {', '.join(missing)}")
        return None
    return KeboolaSource(env["KEBOOLA_API_URL"], env["KEBOOLA_STORAGE_TOKEN"], env["KEBOOLA_BUCKET"], timeout_s)


def window_start(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=days)
