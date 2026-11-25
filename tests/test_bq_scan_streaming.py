"""`/api/v2/scan` downloads a BigQuery result batch by batch, under the cap.

A snapshot of a few million wide rows used to be materialized whole in the
app process (`job.to_arrow()`), serialized to IPC, then decoded again just to
count its rows — about 3.7x the result size at peak. Two such snapshots OOM-
killed a production app at its 10 GiB limit. These tests pin the shape that
fixes it: the helper hands back a lazy reader, the byte cap stops the
download, and the endpoint's row count comes from serialization.
"""

import io
from unittest.mock import MagicMock

import pyarrow as pa
import pytest

from app.api.v2_arrow import parse_ipc_bytes, write_ipc_capped
from connectors.bigquery.access import run_bq_query_to_arrow_stream

_BATCH = pa.record_batch({"a": list(range(1_000)), "b": ["x" * 20] * 1_000})


class _Rows:
    def __init__(self, n_batches, pulled, fail_storage=False, fail_after=None):
        self._n = n_batches
        self._pulled = pulled
        self._fail_storage = fail_storage
        self._fail_after = fail_after

    def to_arrow_iterable(self, bqstorage_client=None):
        if bqstorage_client is not None and self._fail_storage:
            raise RuntimeError("403 PERMISSION_DENIED: readsessions.create")
        self._pulled.setdefault("via", []).append("storage" if bqstorage_client else "rest")
        for i in range(self._n):
            if self._fail_after is not None and i >= self._fail_after:
                raise RuntimeError("Not found: read session expired")
            self._pulled.setdefault("batches", 0)
            self._pulled["batches"] += 1
            yield _BATCH


class _Job:
    job_id = "job-1"
    total_bytes_processed = 10
    total_bytes_billed = 20

    def __init__(self, rows):
        self._rows = rows
        self.to_arrow_calls = 0

    def result(self):
        return self._rows

    def to_arrow(self, **kwargs):
        self.to_arrow_calls += 1
        return pa.table({"a": pa.array([], type=pa.int64())})


def _bq(job):
    client = MagicMock()
    client.query.return_value = job
    client._ensure_bqstorage_client.return_value = object()
    bq = MagicMock()
    bq.client.return_value = client
    return bq


def test_returns_a_lazy_reader_and_never_materializes_the_result():
    from google.cloud import bigquery

    pulled: dict = {}
    job = _Job(_Rows(10_000, pulled))
    bq = _bq(job)
    param = bigquery.ArrayQueryParameter("user_groups", "STRING", ["TeamA"])
    reader, info = run_bq_query_to_arrow_stream(bq, "SELECT 1", labels={}, query_parameters=[param])

    assert bq.client.return_value.query.call_args.kwargs["job_config"].query_parameters == [param]
    assert isinstance(reader, pa.RecordBatchReader)
    assert job.to_arrow_calls == 0
    # Only the first batch (peeked for the schema) has been downloaded.
    assert pulled["batches"] == 1
    assert info == {"bq_job_id": "job-1", "bytes_scanned": 10, "bytes_billed": 20}


def test_a_failure_after_the_first_batch_is_still_a_typed_bigquery_error():
    from connectors.bigquery.access import BqAccessError

    reader, _ = run_bq_query_to_arrow_stream(_bq(_Job(_Rows(10, {}, fail_after=2))), "SELECT 1")

    with pytest.raises(BqAccessError) as exc_info:
        write_ipc_capped(reader, 10**9, io.BytesIO())
    assert exc_info.value.kind == "bq_upstream_error"


def test_byte_cap_stops_the_download():
    pulled: dict = {}
    reader, _ = run_bq_query_to_arrow_stream(_bq(_Job(_Rows(10_000, pulled))), "SELECT 1")

    body = io.BytesIO()
    truncated, rows = write_ipc_capped(reader, 5 * _BATCH.nbytes, body)
    body.seek(0)

    assert truncated is True
    assert rows == parse_ipc_bytes(body).num_rows > 0
    assert pulled["batches"] <= 7


def test_whole_result_under_the_cap_is_complete():
    pulled: dict = {}
    reader, _ = run_bq_query_to_arrow_stream(_bq(_Job(_Rows(4, pulled))), "SELECT 1")

    body = io.BytesIO()
    truncated, rows = write_ipc_capped(reader, 10 * 2**20, body)
    body.seek(0)

    assert truncated is False
    assert rows == 4 * _BATCH.num_rows == parse_ipc_bytes(body).num_rows


def test_storage_read_denied_falls_back_to_rest():
    pulled: dict = {}
    reader, _ = run_bq_query_to_arrow_stream(_bq(_Job(_Rows(3, pulled, fail_storage=True))), "SELECT 1")

    assert reader.read_all().num_rows == 3 * _BATCH.num_rows
    assert pulled["via"] == ["rest"]


def test_other_download_errors_are_not_swallowed():
    """Only a Storage-Read permission refusal takes the REST path; any other
    failure surfaces instead of being retried as a second full download."""

    class _Broken(_Rows):
        def to_arrow_iterable(self, bqstorage_client=None):
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        run_bq_query_to_arrow_stream(_bq(_Job(_Broken(1, {}))), "SELECT 1")


def test_empty_result_keeps_its_schema():
    job = _Job(_Rows(0, {}))
    result, _ = run_bq_query_to_arrow_stream(_bq(job), "SELECT 1")

    body = io.BytesIO()
    truncated, rows = write_ipc_capped(result, 2**20, body)
    body.seek(0)
    assert (rows, truncated) == (0, False)
    assert parse_ipc_bytes(body).schema.names == ["a"]
