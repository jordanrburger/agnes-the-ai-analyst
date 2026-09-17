"""Outbound support sends — payload shape and failure classification.

The pure half of the sender: what goes on the wire, and which answers mean
"never try this again" versus "try again later". No database here; the
delivery wrappers that read and mark rows are covered in
``tests/db_pg/test_support_delivery_pg.py``.

**Classification is the whole point of this module, and it is asymmetric on
purpose.** Recording ``external_error`` takes a row OUT of the send queue
permanently until a human clears it, so the cost of the two mistakes is not
equal: marking a transient failure strands a report nothing will retry, while
failing to mark a permanent one costs one wasted request per tick. So only
answers that genuinely cannot succeed on a retry are permanent, and
everything else — including an auth failure, which is an operator's
misconfiguration and not this report's fault — stays in the queue.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

pytestmark = pytest.mark.usefixtures("_support_env")


@pytest.fixture
def _support_env(monkeypatch):
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "https://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    yield


def _row(**over):
    base = {
        "id": "iss_abc123",
        "number": 42,
        "title": "Tables render raw",
        "body": "the grid shows markdown",
        "kind": "bug",
        "source_surface": "web",
        "created_at": datetime(2026, 9, 17, 12, 0, tzinfo=UTC),
        "created_by_email": "analyst@example.com",
        "page_url": "https://agnes.example.com/chat",
        "context_json": {"app_version": "0.101.0", "chat_session_id": "cs_1"},
        "screenshot_path": None,
    }
    return {**base, **over}


def _comment(**over):
    base = {
        "id": "isc_c1",
        "issue_id": "iss_abc123",
        "body": "still broken",
        "created_at": datetime(2026, 9, 17, 12, 5, tzinfo=UTC),
    }
    return {**base, **over}


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, text: str = ""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def _capture(monkeypatch, response):
    """Patch the HTTP post and record what was sent."""
    import app.services.support_sender as sender

    sent: dict = {}

    def _fake_post(url, **kwargs):
        sent["url"] = url
        sent.update(kwargs)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(sender.httpx, "post", _fake_post)
    return sent


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------


def test_the_file_payload_carries_the_contract_shape(monkeypatch):
    import app.services.support_sender as sender

    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert result.ok and result.external_id == "SUP-7"
    body = sent["json"]
    assert body["contract_version"] == sender.CONTRACT_VERSION
    assert body["op"] == "file"
    assert body["issue"]["id"] == "iss_abc123"
    assert body["issue"]["number"] == 42
    assert body["reporter"]["email"] == "analyst@example.com"
    assert body["context"]["page_url"] == "https://agnes.example.com/chat"
    assert body["context"]["app_version"] == "0.101.0"


def test_timestamps_go_out_with_an_offset(monkeypatch):
    """The receiving side refuses a naive timestamp, and it is right to: the
    same instant sent without an offset orders differently depending on the
    reader's timezone."""
    import app.services.support_sender as sender

    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    sender.post_file(_row())

    created = sent["json"]["issue"]["created_at"]
    assert created.endswith(("+00:00", "Z")), created


def test_a_reporter_without_an_email_still_files(monkeypatch):
    """CLI and MCP reports can have no email. That means no notification on
    the tracker side, which is the tracker's business — refusing to file
    would lose the report entirely."""
    import app.services.support_sender as sender

    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row(created_by_email=None))

    assert result.ok
    assert sent["json"]["reporter"]["email"] is None


def test_the_secret_rides_the_authorization_header_never_the_url(monkeypatch):
    """`CONTRIBUTING.md` security invariants: never put a secret in a URL
    query string, where it lands in every access log along the way."""
    import app.services.support_sender as sender

    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    sender.post_file(_row())

    assert sent["headers"]["Authorization"] == "Bearer " + "s" * 40
    assert "s" * 40 not in sent["url"]


def test_the_comment_payload_carries_the_contract_shape(monkeypatch):
    import app.services.support_sender as sender

    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

    result = sender.post_comment(_comment())

    assert result.ok and result.external_id == "120388"
    body = sent["json"]
    assert body["op"] == "comment"
    assert body["issue_id"] == "iss_abc123"
    assert body["comment"]["id"] == "isc_c1"
    assert body["comment"]["body"] == "still broken"


def test_a_comment_response_without_an_id_is_not_a_success(monkeypatch):
    """The id IS the echo guard. Treating a response that omits it as
    delivered would leave the comment with no `external_comment_id`, so the
    next inbound push re-imports it as a new comment and the reporter sees
    their own words twice.

    Retryable rather than permanent: the likeliest cause is a deployment
    still emitting the pre-rename field name, which a redeploy fixes.
    """
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(200, {"ok": True, "replayed": False}))

    result = sender.post_comment(_comment())

    assert not result.ok
    assert result.permanent_error is None, "a redeploy can fix this — do not strand the comment"


def test_a_file_response_without_a_key_is_not_a_success(monkeypatch):
    """Same reasoning one level up: no key means the report is not linked,
    and recording success would drop it out of the queue unfiled."""
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(200, {"ok": True}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


# ---------------------------------------------------------------------------
# Failure classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 404, 409, 413, 422])
def test_a_4xx_is_permanent(monkeypatch, status):
    """Nothing about retrying a rejected payload makes it acceptable later."""
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(status, {"error": "invalid_payload"}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error and str(status) in result.permanent_error


@pytest.mark.parametrize("status", [401, 403])
def test_an_auth_failure_is_NOT_permanent(monkeypatch, status):
    """The single most important line in this module.

    A bad or unregistered intake secret rejects EVERY report on the instance.
    Recording it as permanent would walk the whole queue, stamp
    `external_error` on every row, and leave an operator who then fixes the
    secret with a backlog that nothing retries and no indication why. The
    failure is the instance's configuration, not this report's content.
    """
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(status, {"error": "unauthorized"}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error is None


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_a_transient_status_stays_in_the_queue(monkeypatch, status):
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(status, {"error": "nope"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


def test_a_transport_failure_stays_in_the_queue(monkeypatch):
    import httpx

    import app.services.support_sender as sender

    _capture(monkeypatch, httpx.ConnectError("no route"))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


def test_an_unparseable_2xx_stays_in_the_queue(monkeypatch):
    """A proxy returning an HTML success page is not a delivery."""
    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(200, None, text="<html>ok</html>"))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


# ---------------------------------------------------------------------------
# Unconfigured
# ---------------------------------------------------------------------------


def test_nothing_is_sent_without_an_intake_url(monkeypatch):
    """An instance that configures no tracker never makes a request. The
    feature is absent, not failing."""
    import app.services.support_sender as sender

    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_URL", raising=False)
    monkeypatch.setattr(sender, "_intake_url", lambda: "")
    called = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None
    assert called == {}, "no HTTP request at all"


def test_nothing_is_sent_without_an_intake_secret(monkeypatch):
    """Unauthenticated delivery is not a fallback. A short secret already
    reads as unset (`support_config.MIN_SECRET_LENGTH`), so this also covers
    an operator who typed one by hand."""
    import app.services.support_sender as sender

    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "tooshort")
    called = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None
    assert called == {}


def test_the_failure_log_never_carries_the_secret_or_the_path(monkeypatch, caplog):
    """Same rule as `post_webhook`'s `_redact_url`: an intake URL can carry a
    token in its path, so only scheme+host is safe to log."""
    import logging

    import app.services.support_sender as sender

    _capture(monkeypatch, _FakeResponse(500, {"error": "boom"}))
    with caplog.at_level(logging.WARNING):
        sender.post_file(_row())

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "s" * 40 not in logged
    assert "/x1" not in logged
    assert "intake.example.com" in logged, "the host is what makes the line actionable"
