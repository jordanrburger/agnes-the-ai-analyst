from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlencode

from src.ops_export import http, settings

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
RETRY_DELAYS_S = (2.0, 4.0, 8.0)
JOB_POLL_START_S = 0.5
JOB_POLL_MAX_S = 2.0
JOB_MAX_WAIT_S = 600.0
TERMINAL_JOB_STATUSES = frozenset({"success", "error", "cancelled", "terminated"})


class StorageError(Exception):
    def __init__(self, step: str, error_class: str, http_status: int | None = None, attempt: int = 1) -> None:
        super().__init__(f"{step}:{error_class}")
        self.step = step
        self.error_class = error_class
        self.http_status = http_status
        self.attempt = attempt


class TableMissing(Exception):
    pass


@dataclass(frozen=True)
class TableDescription:
    columns: list[str]
    primary_key: list[str]


class StorageClient:
    def __init__(
        self,
        connection_host: str,
        import_host: str,
        token: str,
        project_id: str = "",
        *,
        send: Callable[..., tuple[int, bytes]] = http.send,
        sleep: Callable[[float], None] = time.sleep,
        retry_delays_s: Sequence[float] = RETRY_DELAYS_S,
    ) -> None:
        self._connection = f"https://{connection_host}"
        self._import = f"https://{import_host}"
        if settings.is_pat(token) and not project_id:
            raise ValueError("a personal access token needs a project id")
        self._auth_headers = (
            {"Authorization": f"Bearer {token}", "X-KBC-ProjectId": project_id}
            if settings.is_pat(token)
            else {"X-StorageApi-Token": token}
        )
        self._send = send
        self._sleep = sleep
        self._retry_delays_s = tuple(retry_delays_s)

    def _request(
        self, step: str, method: str, url: str, content: bytes | None = None, content_type: str | None = None
    ) -> tuple[int, bytes]:
        headers = {**self._auth_headers, "Accept": "application/json"}
        if content_type:
            headers["Content-Type"] = content_type
        attempts = len(self._retry_delays_s) + 1
        for attempt in range(1, attempts + 1):
            try:
                status, body = self._send(method, url, headers, content)
            except Exception as exc:
                if attempt == attempts:
                    raise StorageError(step, "transport", None, attempt) from exc
                self._sleep(self._retry_delays_s[attempt - 1])
                continue
            if status in RETRY_STATUSES and attempt < attempts:
                self._sleep(self._retry_delays_s[attempt - 1])
                continue
            return status, body
        raise StorageError(step, "exhausted", None, attempts)

    @staticmethod
    def _json(body: bytes) -> dict[str, Any]:
        try:
            parsed = json.loads(body)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def describe(self, table_id: str) -> TableDescription:
        status, body = self._request(
            "describe", "GET", f"{self._connection}/v2/storage/tables/{quote(table_id, safe='.')}"
        )
        if status == 404:
            raise TableMissing(table_id)
        if status != 200:
            raise StorageError("describe", f"http_{status}", status)
        data = self._json(body)
        columns = data.get("columns")
        primary_key = data.get("primaryKey")
        if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
            raise StorageError("describe", "bad_shape", status)
        keys = [k for k in primary_key if isinstance(k, str)] if isinstance(primary_key, list) else []
        if not keys:
            raise StorageError("describe", "no_primary_key", status)
        return TableDescription(columns=list(columns), primary_key=keys)

    def delete_rows(self, table_id: str, filters: Sequence[tuple[str, str, str]]) -> None:
        pairs: list[tuple[str, str]] = []
        for index, (column, operator, value) in enumerate(filters):
            pairs += [
                (f"whereFilters[{index}][column]", column),
                (f"whereFilters[{index}][operator]", operator),
                (f"whereFilters[{index}][values][]", value),
            ]
        status, body = self._request(
            "delete",
            "DELETE",
            f"{self._connection}/v2/storage/tables/{quote(table_id, safe='.')}/rows",
            urlencode(pairs).encode("utf-8"),
            "application/x-www-form-urlencoded",
        )
        if status == 404:
            raise TableMissing(table_id)
        if status not in (200, 202):
            raise StorageError("delete", f"http_{status}", status)
        if status == 202:
            self._wait_job("delete", self._json(body))

    def import_csv(self, table_id: str, gzipped_csv: bytes) -> int | None:
        boundary = "----opsexport" + uuid.uuid4().hex
        fields = (
            ("tableId", table_id),
            ("incremental", "1"),
            ("delimiter", ","),
            ("enclosure", '"'),
        )
        parts: list[bytes] = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
            for name, value in fields
        ]
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="data"; filename="export.csv.gz"\r\n'
                "Content-Type: application/gzip\r\n\r\n"
            ).encode()
            + gzipped_csv
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        status, body = self._request(
            "import",
            "POST",
            f"{self._import}/write-table",
            b"".join(parts),
            f"multipart/form-data; boundary={boundary}",
        )
        if status == 404:
            raise TableMissing(table_id)
        if status not in (200, 201, 202):
            raise StorageError("import", f"http_{status}", status)
        data = self._json(body)
        if status == 202:
            data = self._wait_job("import", data)
        count = data.get("importedRowsCount")
        if count is None and isinstance(data.get("results"), dict):
            count = data["results"].get("importedRowsCount")
        return int(count) if isinstance(count, int) else None

    def _wait_job(self, step: str, job: dict[str, Any]) -> dict[str, Any]:
        job_id = job.get("id") or job.get("jobId")
        if job_id is None:
            raise StorageError(step, "job_without_id")
        waited = 0.0
        delay = JOB_POLL_START_S
        while True:
            status, body = self._request(
                "job_poll", "GET", f"{self._connection}/v2/storage/jobs/{quote(str(job_id), safe='')}"
            )
            if status != 200:
                raise StorageError("job_poll", f"http_{status}", status)
            state = self._json(body)
            job_status = state.get("status")
            if job_status == "success":
                return state
            if job_status in TERMINAL_JOB_STATUSES:
                raise StorageError(step, f"job_{job_status}")
            if waited >= JOB_MAX_WAIT_S:
                raise StorageError("job_poll", "job_timeout")
            self._sleep(delay)
            waited += delay
            delay = min(JOB_POLL_MAX_S, delay * 2)
