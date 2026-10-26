from __future__ import annotations

import json
import re

import httpx
import pytest

from tests.remote import _config
from tests.remote import _content_collections as cc
from tests.remote import test_content_collections as collections_suite
from tests.remote._client import RemoteClient

BASE_URL = "https://instance.example.com"
COLLECTION = "col_1"
FILES_PATH = f"/api/collections/{COLLECTION}/files"
REINGEST_PATH = re.compile(rf"^{FILES_PATH}/(?P<file_id>[^/]+)/reingest$")
VERTEX_429 = (
    "RateLimitError: Error code: 429 - {'error': {'code': 429, 'message': 'Quota exceeded for "
    "aiplatform.googleapis.com/eu-west1 base_model: anthropic-claude-haiku-4-5'}}"
)
ANTHROPIC_429 = "RateLimitError: Error code: 429 - {'type': 'error', 'error': {'type': 'rate_limit_error'}}"
SERVER_500 = "InternalServerError: Error code: 500 - {'type': 'error', 'error': {'type': 'api_error'}}"
AUTH_401 = "AuthenticationError: Error code: 401 - invalid x-api-key"
IMAGE_ENTRY = collections_suite.IMAGE_PLANTED[0]
RETRY_ENV = ("AGNES_RC_VISION_RETRIES", "AGNES_RC_VISION_BACKOFF_S", "AGNES_RC_VISION_BACKOFF_MAX_S")


def _image_row(file_id: str, status: str, detail: dict) -> dict:
    return {"file_id": file_id, "filename": f"{file_id}.png", "processing_status": status, "processing_detail": detail}


def _vision_failed(file_id: str, error: str) -> dict:
    note = f"vision call failed, image not transcribed: {error}"
    return _image_row(file_id, "pending", {"tier": 2, "kind": "image", "note": note, "vision_error": error})


def _indexed(file_id: str) -> dict:
    return _image_row(file_id, "indexed", {"tier": 2, "kind": "image", "chunk_count": 1, "vision_used": True})


def _awaiting(file_id: str) -> dict:
    return _image_row(file_id, "pending", {"tier": 2, "kind": "image", "note": "awaiting vision (no model/key)"})


def _reingest_requested(file_id: str) -> dict:
    return _image_row(file_id, "pending", {"reason": "reingest requested"})


class FakeInstance:
    def __init__(self, rows: dict[str, dict], outcomes: dict[str, list[dict]], *, reingest_status: int = 202) -> None:
        self.rows = dict(rows)
        self.outcomes = {file_id: list(queue) for file_id, queue in outcomes.items()}
        self.reingest_status = reingest_status
        self.reingested: list[str] = []
        self.in_flight: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        match = REINGEST_PATH.match(request.url.path)
        if request.method == "POST" and match:
            file_id = match["file_id"]
            self.reingested.append(file_id)
            if self.reingest_status != 202:
                return httpx.Response(self.reingest_status, json={"detail": "reingest_in_progress"})
            self.rows[file_id] = _reingest_requested(file_id)
            self.in_flight.add(file_id)
            return httpx.Response(202, json=self.rows[file_id])
        if request.method == "GET" and request.url.path == FILES_PATH:
            listing = list(self.rows.values())
            for file_id in sorted(self.in_flight):
                self.rows[file_id] = self.outcomes[file_id].pop(0)
            self.in_flight.clear()
            return httpx.Response(200, json={"files": listing, "total": len(listing)})
        return httpx.Response(404, json={"detail": "not_found"})


def _client(instance: FakeInstance) -> RemoteClient:
    client = RemoteClient(BASE_URL, "token", 5.0, label="admin")
    client._client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(instance.handle))
    return client


@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    recorded: list[float] = []
    monkeypatch.setattr(cc.time, "sleep", recorded.append)
    return recorded


@pytest.fixture
def config(monkeypatch: pytest.MonkeyPatch):
    def load(**env: str) -> _config.RemoteConfig:
        monkeypatch.setattr(_config, "_CONFIG", None)
        for name in (*RETRY_ENV, "AGNES_RC_INGEST_TIMEOUT_S", "AGNES_RC_POLL_INTERVAL_S"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return _config.get_config()

    return load


@pytest.mark.parametrize("error", [VERTEX_429, ANTHROPIC_429])
def test_a_vision_rate_limit_is_recognised(error: str) -> None:
    row = _vision_failed("cf_1", error)
    assert cc.vision_rate_limited(row)
    assert cc.is_settled(row)


def test_the_reason_is_read_from_the_note_when_vision_error_is_absent() -> None:
    row = _vision_failed("cf_1", VERTEX_429)
    del row["processing_detail"]["vision_error"]
    row["processing_detail"] = json.dumps(row["processing_detail"])
    assert cc.vision_rate_limited(row)


@pytest.mark.parametrize("error", [SERVER_500, AUTH_401])
def test_another_vision_failure_is_settled_but_not_a_rate_limit(error: str) -> None:
    row = _vision_failed("cf_1", error)
    assert cc.is_settled(row)
    assert not cc.vision_rate_limited(row)


@pytest.mark.parametrize(
    "row",
    [
        _indexed("cf_1"),
        _awaiting("cf_1"),
        _reingest_requested("cf_1"),
        _image_row("cf_1", "needs_review", {"reason": "extraction produced no text chunks", "note": ANTHROPIC_429}),
        _image_row("cf_1", "pending", {"note": "vision model returned no text for this image"}),
    ],
    ids=["indexed", "awaiting-vision", "reingest-requested", "needs-review", "empty-transcript"],
)
def test_only_a_pending_vision_failure_counts_as_a_rate_limit(row: dict) -> None:
    assert not cc.vision_rate_limited(row)


def test_a_rate_limited_image_is_skipped_as_infra(config) -> None:
    config(AGNES_RC_VISION_RETRIES="2")
    with pytest.raises(pytest.skip.Exception) as skipped:
        cc.skip_if_vision_rate_limited("q3-revenue-by-region.png", _vision_failed("cf_1", VERTEX_429))
    message = str(skipped.value)
    assert message.startswith("vision rate-limited (infra): q3-revenue-by-region.png")
    assert "after 2 re-ingests" in message
    assert "Quota exceeded" in message


@pytest.mark.parametrize(
    "row", [_vision_failed("cf_1", SERVER_500), _indexed("cf_1"), _awaiting("cf_1")], ids=["500", "indexed", "awaiting"]
)
def test_anything_but_a_rate_limit_is_not_skipped(config, row: dict) -> None:
    config()
    try:
        cc.skip_if_vision_rate_limited("chart.png", row)
    except pytest.skip.Exception as skipped:
        pytest.fail(f"a row that is not rate-limited was skipped: {skipped}")


def test_retry_config_has_defaults_and_env_overrides(config) -> None:
    defaults = config()
    assert defaults.vision_retries == _config.NUMERIC_DEFAULTS["AGNES_RC_VISION_RETRIES"]
    assert defaults.vision_backoff_s == _config.NUMERIC_DEFAULTS["AGNES_RC_VISION_BACKOFF_S"]
    assert defaults.vision_backoff_max_s == _config.NUMERIC_DEFAULTS["AGNES_RC_VISION_BACKOFF_MAX_S"]
    tuned = config(AGNES_RC_VISION_RETRIES="5", AGNES_RC_VISION_BACKOFF_S="7", AGNES_RC_VISION_BACKOFF_MAX_S="20")
    assert (tuned.vision_retries, tuned.vision_backoff_s, tuned.vision_backoff_max_s) == (5, 7.0, 20.0)
    assert [cc.vision_backoff_s(attempt) for attempt in range(4)] == [7.0, 14.0, 20.0, 20.0]
    with pytest.raises(ValueError, match="AGNES_RC_VISION_RETRIES"):
        config(AGNES_RC_VISION_RETRIES="0")
    with pytest.raises(ValueError, match="AGNES_RC_VISION_RETRIES must be a whole number"):
        config(AGNES_RC_VISION_RETRIES="0.5")


def test_a_rate_limited_image_is_reingested_until_it_indexes(config, sleeps) -> None:
    config(AGNES_RC_VISION_RETRIES="3", AGNES_RC_VISION_BACKOFF_S="10", AGNES_RC_VISION_BACKOFF_MAX_S="15")
    rows = {"cf_1": _vision_failed("cf_1", VERTEX_429), "cf_2": _indexed("cf_2")}
    instance = FakeInstance(rows, {"cf_1": [_vision_failed("cf_1", VERTEX_429), _indexed("cf_1")]})
    result = cc.retry_rate_limited_vision(_client(instance), COLLECTION, rows)
    assert result["cf_1"]["processing_status"] == "indexed"
    assert result["cf_2"] == rows["cf_2"]
    assert instance.reingested == ["cf_1", "cf_1"]
    backoffs = [s for s in sleeps if s != _config.NUMERIC_DEFAULTS["AGNES_RC_POLL_INTERVAL_S"]]
    assert backoffs == [10.0, 15.0]


def test_a_persistent_rate_limit_stops_after_the_configured_retries(config, sleeps) -> None:
    config(AGNES_RC_VISION_RETRIES="2", AGNES_RC_VISION_BACKOFF_S="10", AGNES_RC_VISION_BACKOFF_MAX_S="60")
    rows = {"cf_1": _vision_failed("cf_1", VERTEX_429)}
    instance = FakeInstance(rows, {"cf_1": [_vision_failed("cf_1", VERTEX_429)] * 5})
    result = cc.retry_rate_limited_vision(_client(instance), COLLECTION, rows)
    assert instance.reingested == ["cf_1", "cf_1"]
    assert cc.vision_rate_limited(result["cf_1"])
    with pytest.raises(pytest.skip.Exception, match=r"vision rate-limited \(infra\)"):
        cc.skip_if_vision_rate_limited("cf_1.png", result["cf_1"])


def test_a_retry_that_fails_for_another_reason_is_not_hidden(config, sleeps) -> None:
    config(AGNES_RC_VISION_RETRIES="3")
    rows = {"cf_1": _vision_failed("cf_1", VERTEX_429)}
    instance = FakeInstance(rows, {"cf_1": [_vision_failed("cf_1", AUTH_401)]})
    result = cc.retry_rate_limited_vision(_client(instance), COLLECTION, rows)
    assert instance.reingested == ["cf_1"]
    assert cc.vision_failed(result["cf_1"]) and not cc.vision_rate_limited(result["cf_1"])
    cc.skip_if_vision_rate_limited("cf_1.png", result["cf_1"])
    assert "AuthenticationError" in cc.status_line(result["cf_1"])


def test_nothing_is_reingested_without_a_rate_limit(config, sleeps) -> None:
    config()
    rows = {"cf_1": _indexed("cf_1"), "cf_2": _vision_failed("cf_2", SERVER_500), "cf_3": _awaiting("cf_3")}
    instance = FakeInstance(rows, {})
    assert cc.retry_rate_limited_vision(_client(instance), COLLECTION, rows) == rows
    assert cc.retry_vision_row(_client(instance), COLLECTION, {}) == {}
    assert instance.reingested == []
    assert sleeps == []


def test_a_refused_reingest_fails_loudly(config, sleeps) -> None:
    config(AGNES_RC_VISION_RETRIES="1")
    rows = {"cf_1": _vision_failed("cf_1", VERTEX_429)}
    instance = FakeInstance(rows, {}, reingest_status=409)
    with pytest.raises(AssertionError, match="re-ingest of a vision rate-limited image must be accepted"):
        cc.retry_vision_row(_client(instance), COLLECTION, rows["cf_1"])


def _corpus_with(row: dict, *, preview: str | None = None) -> cc.UploadedCorpus:
    corpus = cc.UploadedCorpus(collection_id=COLLECTION)
    corpus.upload_status[IMAGE_ENTRY["path"]] = 201
    corpus.upload_row[IMAGE_ENTRY["path"]] = {"file_id": row["file_id"]}
    corpus.rows[IMAGE_ENTRY["path"]] = row
    if preview is not None:
        corpus._previews[IMAGE_ENTRY["path"]] = (preview, {})
    return corpus


def test_the_corpus_image_check_skips_a_rate_limit_as_infra(config) -> None:
    config()
    corpus = _corpus_with(_vision_failed("cf_1", VERTEX_429))
    with pytest.raises(pytest.skip.Exception, match=r"vision rate-limited \(infra\)"):
        collections_suite.test_corpus_file_is_processed(corpus, IMAGE_ENTRY)


def test_the_corpus_image_check_still_fails_another_vision_error(config) -> None:
    config()
    corpus = _corpus_with(_vision_failed("cf_1", SERVER_500))
    with pytest.raises(AssertionError, match="InternalServerError"):
        collections_suite.test_corpus_file_is_processed(corpus, IMAGE_ENTRY)


def test_the_transcript_check_skips_a_rate_limit_as_infra(config) -> None:
    config()
    corpus = _corpus_with(_vision_failed("cf_1", ANTHROPIC_429))
    with pytest.raises(pytest.skip.Exception, match=r"vision rate-limited \(infra\)"):
        collections_suite.test_image_text_is_transcribed_when_vision_is_on(corpus, None, IMAGE_ENTRY)


def test_the_transcript_check_fails_a_vision_error_on_its_status(config) -> None:
    config()
    corpus = _corpus_with(_vision_failed("cf_1", AUTH_401))
    with pytest.raises(AssertionError, match="must be indexed.*AuthenticationError"):
        collections_suite.test_image_text_is_transcribed_when_vision_is_on(corpus, None, IMAGE_ENTRY)


def test_the_transcript_check_fails_a_wrong_transcript(config) -> None:
    config()
    corpus = _corpus_with(_indexed("cf_1"), preview="a transcript without the planted text")
    with pytest.raises(AssertionError, match="vision transcript must carry the planted text"):
        collections_suite.test_image_text_is_transcribed_when_vision_is_on(corpus, None, IMAGE_ENTRY)


def test_an_image_gone_after_reingest_is_reported_missing_not_rate_limited(config, sleeps) -> None:
    config(AGNES_RC_VISION_RETRIES="2", AGNES_RC_INGEST_TIMEOUT_S="0.05")
    rows = {"cf_1": _vision_failed("cf_1", VERTEX_429), "cf_2": _indexed("cf_2")}
    instance = FakeInstance(rows, {"cf_1": [_vision_failed("cf_1", VERTEX_429)]})
    client = _client(instance)
    original = instance.handle

    def vanish(request: httpx.Request) -> httpx.Response:
        response = original(request)
        if request.method == "POST":
            instance.rows.pop("cf_1")
            instance.in_flight.discard("cf_1")
        return response

    client._client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(vanish))
    result = cc.retry_rate_limited_vision(client, COLLECTION, rows)
    assert "cf_1" not in result
    assert result["cf_2"] == rows["cf_2"]
    assert instance.reingested == ["cf_1"]
    gone = cc.retry_vision_row(client, COLLECTION, rows["cf_1"])
    assert gone == {}
    assert cc.status_line(gone) == "status=missing"
