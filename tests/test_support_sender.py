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

import contextlib
import logging
from datetime import UTC, datetime, timedelta

import pytest

import app.services.support_sender as sender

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
        "author_kind": "reporter",
        "author_display_name": None,
        "author_email": "analyst@example.com",
    }
    return {**base, **over}


class _FakeResponse:
    def __init__(self, status_code: int, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


class _FakeClient:
    def __init__(self, response, sent: dict):
        self._response = response
        self._sent = sent

    def post(self, url, **kwargs):
        self._sent["url"] = url
        self._sent.update(kwargs)
        if isinstance(self._response, Exception):
            raise self._response
        return self._response


def _capture(monkeypatch, response):
    """Patch the pooled client and record what was sent.

    The seam is `_client()`, not `httpx.post`: sends go through the shared
    SSRF-guarded client so this destination gets the same transport as every
    other outbound fetch.
    """
    sent: dict = {}
    monkeypatch.setattr(sender, "_client", lambda: _FakeClient(response, sent))
    return sent


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------


def test_the_file_payload_carries_the_contract_shape(monkeypatch):
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert result.ok and result.external_id == "SUP-7"
    body = sent["json"]
    assert body["contract_version"] == sender.CONTRACT_VERSION
    assert body["op"] == "file"
    assert body["issue"]["id"] == "iss_abc123"
    assert body["issue"]["number"] == 42
    # `kind` is off the contract. `_row()` still carries one — the column is
    # NOT NULL DEFAULT 'bug' and a programmatic caller can still set it — so
    # this proves the sender DROPS it rather than the fixture never having had
    # one to send.
    assert _row()["kind"] == "bug"
    assert "kind" not in body["issue"]
    assert body["reporter"]["email"] == "analyst@example.com"
    assert body["context"]["page_url"] == "https://agnes.example.com/chat"
    assert body["context"]["app_version"] == "0.101.0"


def test_the_reporter_cannot_supply_the_triage_lines(monkeypatch):
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    forged = {"app_version": "0.101.0", "triage_responder": "Support", "passed_on_by": "Boss"}

    sender.post_file(_row(context_json=forged))

    assert sent["json"]["context"] == {"app_version": "0.101.0", "page_url": "https://agnes.example.com/chat"}


def test_timestamps_go_out_with_an_offset(monkeypatch):
    """The receiving side refuses a naive timestamp, and it is right to: the
    same instant sent without an offset orders differently depending on the
    reader's timezone."""
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    sender.post_file(_row())

    created = sent["json"]["issue"]["created_at"]
    assert created.endswith(("+00:00", "Z")), created


def test_a_reporter_without_an_email_still_files(monkeypatch):
    """CLI and MCP reports can have no email. That means no notification on
    the tracker side, which is the tracker's business — refusing to file
    would lose the report entirely."""
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row(created_by_email=None))

    assert result.ok
    assert sent["json"]["reporter"]["email"] is None


def test_the_secret_rides_the_authorization_header_never_the_url(monkeypatch):
    """`CONTRIBUTING.md` security invariants: never put a secret in a URL
    query string, where it lands in every access log along the way."""
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    sender.post_file(_row())

    assert sent["headers"]["Authorization"] == "Bearer " + "s" * 40
    assert "s" * 40 not in sent["url"]


def test_the_comment_payload_carries_the_contract_shape(monkeypatch):
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

    result = sender.post_comment(_comment())

    assert result.ok and result.external_id == "120388"
    body = sent["json"]
    assert body["op"] == "comment"
    assert body["issue_id"] == "iss_abc123"
    assert body["comment"]["id"] == "isc_c1"
    assert body["comment"]["body"] == "still broken"
    assert body["comment"]["author_kind"] == "reporter"


def test_an_admin_reply_says_who_wrote_it(monkeypatch):
    """Without this the receiver builds its ticket line from the reporter, so
    an admin's words reach the tracker under the reporter's name. That is why
    the queue refused to send one at all until the field existed.

    The name is the author's email: `author_display_name` is the tracker's
    name for a comment that came FROM it and is null for one written here, so
    the email is all this row holds and it is what `/admin/issues` shows.
    """
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

    sender.post_comment(_comment(author_kind="admin", author_email="ops@example.com"))

    assert sent["json"]["comment"]["author_kind"] == "admin"
    assert sent["json"]["comment"]["author_display_name"] == "ops@example.com"


def test_a_synced_display_name_wins_over_the_email(monkeypatch):
    """Precedence, not a preference: a name is what a reader wants and the
    email is the fallback, which is the order `/me/issues` renders in too."""
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

    sender.post_comment(_comment(author_display_name="Jana Nováková"))

    assert sent["json"]["comment"]["author_display_name"] == "Jana Nováková"


def test_a_comment_response_without_an_id_is_not_a_success(monkeypatch):
    """The id IS the echo guard. Treating a response that omits it as
    delivered would leave the comment with no `external_comment_id`, so the
    next inbound push re-imports it as a new comment and the reporter sees
    their own words twice.

    Retryable rather than permanent: the likeliest cause is a deployment
    still emitting the pre-rename field name, which a redeploy fixes.
    """
    _capture(monkeypatch, _FakeResponse(200, {"ok": True, "replayed": False}))

    result = sender.post_comment(_comment())

    assert not result.ok
    assert result.permanent_error is None, "a redeploy can fix this — do not strand the comment"


def test_a_file_response_without_a_key_is_not_a_success(monkeypatch):
    """Same reasoning one level up: no key means the report is not linked,
    and recording success would drop it out of the queue unfiled."""
    _capture(monkeypatch, _FakeResponse(200, {"ok": True}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


_EVERY_OP = {
    "changes": lambda put: sender.post_changes({"contract_version": 1, "op": "changes"}),
    "file": lambda put: sender.post_file(_row()),
    "comment": lambda put: sender.post_comment(_comment()),
    "comment_attachment": lambda put: (put(_upload()), sender.post_comment_attachment(_upload())),
    "participant": lambda put: sender.post_participant(
        {"id": "isp_1", "issue_id": "iss_abc123", "action": "add", "email": "p@example.com"}
    ),
    "rebind": lambda put: sender.post_rebind("iss_abc123", "SUP-1", 42),
    "withdraw": lambda put: sender.post_withdraw(
        {"issue_id": "iss_abc123", "issue_number": 42, "external_key": "SUP-7"}
    ),
    "attachment_get": lambda put: sender._attachment_get(
        {"issue_id": "iss_abc123", "external_attachment_id": "26872"}, None
    ),
}


@pytest.mark.parametrize("op", sorted(_EVERY_OP))
def test_every_op_carries_the_build_tag(monkeypatch, _stored, op):
    monkeypatch.setenv("AGNES_BUILD_TAG", "stable-2026.11.8241")
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True}))

    with contextlib.suppress(Exception):
        _EVERY_OP[op](_stored)

    assert sent["headers"]["X-Agnes-Build"] == "stable-2026.11.8241"
    assert sent["json"]["op"] == op


@pytest.mark.parametrize("tag", [None, "", "unknown", "two words"])
def test_no_build_header_without_a_known_tag(monkeypatch, tag):
    if tag is None:
        monkeypatch.delenv("AGNES_BUILD_TAG", raising=False)
    else:
        monkeypatch.setenv("AGNES_BUILD_TAG", tag)
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True}))

    sender.post_changes({"contract_version": 1, "op": "changes"})

    assert sent["headers"]["Authorization"] == "Bearer " + "s" * 40
    assert "X-Agnes-Build" not in sent["headers"]


# ---------------------------------------------------------------------------
# Failure classification
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 404, 413, 422])
def test_a_4xx_the_tracker_authored_is_permanent(monkeypatch, status):
    """Nothing about retrying a payload the tracker rejected makes it
    acceptable later — when the tracker is the one rejecting it."""
    _capture(monkeypatch, _FakeResponse(status, {"error": "invalid_payload", "retryable": False}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error and str(status) in result.permanent_error


@pytest.mark.parametrize("status", [400, 404, 405, 415])
def test_a_4xx_with_no_tracker_body_is_retried(monkeypatch, status):
    """The blast-radius guard, on the URL instead of the secret.

    The tracker states `retryable` on every refusal it authors, so a 4xx with
    no such body is evidence the peer is not the tracker: a mistyped
    `AGNES_SUPPORT_INTAKE_URL` hitting someone's web server, a WAF, a proxy.
    Reading a status table there would stamp `external_error` on the entire
    backlog on the first tick after a typo — the identical failure this module
    refuses to accept for a bad secret.
    """
    _capture(monkeypatch, _FakeResponse(status, None))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error is None, "a typo'd URL must not strand every report"


@pytest.mark.parametrize("status", [401, 403])
def test_an_auth_failure_is_NOT_permanent(monkeypatch, status):
    """The single most important line in this module.

    A bad or unregistered intake secret rejects EVERY report on the instance.
    Recording it as permanent would walk the whole queue, stamp
    `external_error` on every row, and leave an operator who then fixes the
    secret with a backlog that nothing retries and no indication why. The
    failure is the instance's configuration, not this report's content.
    """
    _capture(monkeypatch, _FakeResponse(status, {"error": "unauthorized"}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error is None


@pytest.mark.parametrize("status", [408, 429, 500, 502, 503, 504])
def test_a_transient_status_stays_in_the_queue(monkeypatch, status):
    _capture(monkeypatch, _FakeResponse(status, {"error": "nope"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


def test_a_429_is_a_rate_limit_not_a_wrong_url(monkeypatch, caplog):
    _capture(monkeypatch, _FakeResponse(429, None, {"Retry-After": "120"}))

    with caplog.at_level(logging.WARNING, logger=sender.logger.name):
        result = sender.post_file(_row())

    assert result.permanent_error is None and result.retry_after_seconds == 120
    assert [r.levelno for r in caplog.records] == [logging.WARNING], "a rate limit is not a wrong URL"


@pytest.mark.parametrize(
    ("retry_after", "expected"),
    [(None, 60.0), (300.0, 300.0), (2000.0, None)],
)
def test_the_early_retry_waits_for_retry_after_up_to_the_interval(monkeypatch, retry_after, expected):
    queued: list = []

    class _Jobs:
        def enqueue(self, kind, payload, **kw):
            queued.append(kw["run_after"])

    monkeypatch.setattr("src.repositories.jobs_repo", lambda: _Jobs())
    monkeypatch.setattr(sender.support_config, "retry_interval_seconds", lambda: 900)
    before = datetime.now(UTC)

    sender._retry_soon(1, sender.SendResult(retry_after_seconds=retry_after))

    if expected is None:
        assert queued == [], "past the interval the periodic tick retries it no later"
    else:
        [run_after] = queued
        assert expected <= (run_after - before).total_seconds() < expected + 5


def test_retry_after_is_read_as_seconds_or_an_http_date():
    from email.utils import format_datetime

    in_five_minutes = format_datetime(datetime.now(UTC) + timedelta(minutes=5), usegmt=True)

    assert sender._retry_after_seconds("90") == 90
    assert 290 <= sender._retry_after_seconds(in_five_minutes) <= 300
    assert sender._retry_after_seconds("soon") is None
    assert sender._retry_after_seconds("\u00b2") is None
    assert sender._retry_after_seconds(None) is None


def test_a_transport_failure_stays_in_the_queue(monkeypatch):
    import httpx

    _capture(monkeypatch, httpx.ConnectError("no route"))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


def test_an_unparseable_2xx_stays_in_the_queue(monkeypatch):
    """A proxy returning an HTML success page is not a delivery."""
    _capture(monkeypatch, _FakeResponse(200, None))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


# ---------------------------------------------------------------------------
# Unconfigured
# ---------------------------------------------------------------------------


def test_nothing_is_sent_without_an_intake_url(monkeypatch):
    """An instance that configures no tracker never makes a request. The
    feature is absent, not failing."""
    monkeypatch.delenv("AGNES_SUPPORT_INTAKE_URL", raising=False)
    monkeypatch.setattr("app.support_config.intake_url", lambda: "")
    called = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None
    assert called == {}, "no HTTP request at all"


def test_nothing_is_sent_without_an_intake_secret(monkeypatch):
    """Unauthenticated delivery is not a fallback. A short secret already
    reads as unset (`support_config.MIN_SECRET_LENGTH`), so this also covers
    an operator who typed one by hand."""
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "tooshort")
    called = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None
    assert called == {}


def test_the_failure_log_never_carries_the_secret_or_the_path(monkeypatch, caplog):
    """Same rule as `post_webhook`'s `_redact_url`: an intake URL can carry a
    token in its path, so only scheme+host is safe to log."""
    import logging

    _capture(monkeypatch, _FakeResponse(500, {"error": "boom"}))
    with caplog.at_level(logging.WARNING):
        sender.post_file(_row())

    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "s" * 40 not in logged
    assert "/x1" not in logged
    assert "intake.example.com" in logged, "the host is what makes the line actionable"


# ---------------------------------------------------------------------------
# The tracker states its own intent
# ---------------------------------------------------------------------------


def test_the_trackers_retryable_flag_beats_the_status_table(monkeypatch):
    """Its error contract carries `retryable`, so inferring from the number
    would be second-guessing a peer that already said what it meant."""
    _capture(monkeypatch, _FakeResponse(400, {"error": "jira_unavailable", "retryable": True}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error is None, "a 400 the tracker calls retryable must stay queued"


def test_a_retryable_false_is_permanent_even_on_a_5xx(monkeypatch):
    """The flag wins in both directions, or it is not the contract."""
    _capture(monkeypatch, _FakeResponse(503, {"error": "invalid_payload", "retryable": False}))

    result = sender.post_file(_row())

    assert result.permanent_error and "invalid_payload" in result.permanent_error


def test_409_is_retried_because_this_features_other_half_means_retry_by_it(monkeypatch):
    """`app/api/support.py` answers 409 `apply_conflict` to mean "re-push".
    One feature must not read one status two ways."""
    _capture(monkeypatch, _FakeResponse(409, None))

    result = sender.post_file(_row())

    assert not result.ok and result.permanent_error is None


def test_an_auth_failure_overrides_even_an_explicit_retryable_false(monkeypatch):
    """The tracker marks `unauthorized` non-retryable, reasonably from where
    it sits. Honoring it here would stamp `external_error` on every report on
    the instance during a bad-secret window and leave a silent backlog after
    the fix."""
    _capture(monkeypatch, _FakeResponse(401, {"error": "unauthorized", "retryable": False}))

    result = sender.post_file(_row())

    assert not result.ok
    assert result.permanent_error is None


def test_the_send_is_not_gated_on_the_warehouse_attach_allowlist(monkeypatch):
    """That list authorizes warehouse credentials into a DuckDB ATTACH.

    Reusing it would make an operator authorize the support tracker for
    warehouse egress to turn support on, and would silently stop mirroring on
    every instance that has pinned it — which is the whole point of pinning
    it. `src/orchestrator_security.py` says consumer classes must not share
    membership by accident.
    """
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))
    monkeypatch.setattr("src.orchestrator_security.is_attach_host_allowed", lambda url: False)

    assert sender.post_file(_row()).ok
    assert sent["url"] == "https://intake.example.com/x1"


def test_a_cleartext_intake_url_never_gets_the_secret(monkeypatch, caplog):
    """A typo in the scheme must not put the bearer token on the wire.

    Every request this module makes carries a >=32-character shared secret in
    an `Authorization` header, and `support_config` does no scheme validation
    at all — so `http://` in `instance.yaml` or the env would ship that secret
    in cleartext on every send, for ever, with nothing in the failure path
    noticing. The refusal is BEFORE the post, not a transport error after it.
    """
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_URL", "http://intake.example.com/x1")
    monkeypatch.setenv("AGNES_SUPPORT_INTAKE_SECRET", "s" * 40)
    sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-7"}))

    with caplog.at_level("ERROR"):
        result = sender.post_file(_row())

    assert sent == {}, "the secret reached the wire over cleartext"
    assert result.ok is False
    # Retryable, never stamped: the fix is configuration, and the queued
    # reports have to survive it.
    assert result.permanent_error is None
    assert "AGNES_SUPPORT_INTAKE_URL" in caplog.text
    assert "s" * 40 not in caplog.text


def test_the_pooled_client_refuses_to_downgrade_to_cleartext(monkeypatch):
    """The other half, which no other test in this file reaches.

    Every test here patches `_client()` itself, so the client's own
    construction — and the `https_only` it is built with — was never
    exercised by anything. `_refuse_cleartext` checks the CONFIGURED url; only
    the transport can refuse a redirect that downgrades mid-chain, and that is
    the hop an attacker controls.
    """
    monkeypatch.setattr(sender, "_shared_client", None)

    client = sender._client()

    try:
        assert client._transport._https_only is True
    finally:
        # Close it rather than orphaning the slot — dropping the reference
        # leaks the connection pool, which is the whole point of `close_client`.
        sender.close_client()


class TestAnInstanceThatMirrorsNothingSaysSo:
    """#2655: reports accepted, none mirrored, nothing anywhere saying why.

    The warning is wired into `_deliver_report` and not into `_post`, boot or
    import, because this is the one place BOTH halves of the ambiguity are
    known at once: a report exists and wants filing, and nothing can file it.
    `_post` is not even reached on a bare instance — `cutover_at()` is None,
    so delivery returns before any send — which is why the log was empty on
    production.
    """

    @pytest.fixture(autouse=True)
    def _forget_previous_warnings(self):
        """`support_config._warned` is process-global; a warn-once assertion
        is meaningless on a set somebody else already primed."""
        from app import support_config

        support_config._warned.clear()
        yield
        support_config._warned.clear()

    @pytest.fixture
    def _unconfigured(self, monkeypatch):
        for name in ("AGNES_SUPPORT_INTAKE_URL", "AGNES_SUPPORT_INTAKE_SECRET", "AGNES_SUPPORT_CUTOVER_AT"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *p, default=None: default)

    def _repo(self, monkeypatch, *rows):
        by_id = {row["id"]: row for row in rows}

        class _Repo:
            def get(self, issue_id):
                return by_id.get(issue_id)

            def mark_external_filed(self, issue_id, *, external_key):
                by_id[issue_id]["external_key"] = external_key
                return True

        monkeypatch.setattr(sender, "_repo", lambda: _Repo())

    def _warnings(self, caplog) -> list[str]:
        return [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]

    def test_delivering_a_report_it_cannot_mirror_says_so_once(self, monkeypatch, caplog, _unconfigured):
        self._repo(monkeypatch, _row(id="iss_1"), _row(id="iss_2"))
        with caplog.at_level(logging.WARNING):
            assert sender.deliver_report("iss_1") is False
            assert sender.deliver_report("iss_2") is False
            assert sender.deliver_report("iss_1") is False
        (said,) = self._warnings(caplog)
        assert "AGNES_SUPPORT_INTAKE_URL" in said
        assert "AGNES_SUPPORT_INTAKE_SECRET" in said

    def test_a_configured_instance_is_not_warned_about(self, monkeypatch, caplog):
        """The pytestmark fixture sets both credentials; the cutover is what
        is left, and with it set the mirror genuinely works."""
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2020-01-01T00:00:00+00:00")
        self._repo(monkeypatch, _row(id="iss_1"))
        _capture(monkeypatch, _FakeResponse(200, {"ok": True, "issue_key": "SUP-9"}))
        with caplog.at_level(logging.WARNING):
            sender.deliver_report("iss_1")
        assert self._warnings(caplog) == []

    def test_a_report_already_filed_says_nothing(self, monkeypatch, caplog, _unconfigured):
        """The warning sits AFTER the preconditions on purpose. A row already
        filed, errored or resolved does not want mirroring, so it is not
        evidence of the ambiguity and must not speak for it."""
        self._repo(monkeypatch, _row(id="iss_1", external_key="SUP-1"))
        with caplog.at_level(logging.WARNING):
            assert sender.deliver_report("iss_1") is True
        assert self._warnings(caplog) == []

    def test_a_report_a_configured_cutover_excludes_says_nothing(self, monkeypatch, caplog):
        """The cutover is set, the credentials are not, and this report
        predates the cutover. Setting the credentials would still not send
        it, so naming them would point the operator at a repair that moves
        nothing. Same boundary the /admin/issues notice applies."""
        for name in ("AGNES_SUPPORT_INTAKE_URL", "AGNES_SUPPORT_INTAKE_SECRET"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *p, default=None: default)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-09-18T00:00:00+00:00")
        self._repo(monkeypatch, _row(id="iss_old", created_at=datetime(2026, 9, 17, tzinfo=UTC)))
        with caplog.at_level(logging.WARNING):
            assert sender.deliver_report("iss_old") is False
        assert self._warnings(caplog) == []

    def test_a_report_after_a_configured_cutover_still_says_so(self, monkeypatch, caplog):
        """The other side of the same boundary: this one WOULD go once the
        credentials exist, so the credentials are worth naming."""
        for name in ("AGNES_SUPPORT_INTAKE_URL", "AGNES_SUPPORT_INTAKE_SECRET"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setattr("app.support_config._get_value", lambda *p, default=None: default)
        monkeypatch.setenv("AGNES_SUPPORT_CUTOVER_AT", "2026-09-16T00:00:00+00:00")
        self._repo(monkeypatch, _row(id="iss_new", created_at=datetime(2026, 9, 17, tzinfo=UTC)))
        with caplog.at_level(logging.WARNING):
            assert sender.deliver_report("iss_new") is False
        (said,) = self._warnings(caplog)
        assert "AGNES_SUPPORT_INTAKE_URL" in said
        assert "AGNES_SUPPORT_CUTOVER_AT" not in said, "the cutover is set; only what is missing is named"

    def test_an_instance_with_no_reports_says_nothing(self, monkeypatch, caplog, _unconfigured):
        """Nothing calls `_deliver_report` without a report, and a row that
        has vanished under the background task is not one either."""
        self._repo(monkeypatch)
        with caplog.at_level(logging.WARNING):
            assert sender.deliver_report("iss_gone") is False
        assert self._warnings(caplog) == []


class TestACommentWaitsForItsUploads:
    """The deferral step 3 reads before it sends anything.

    The exact shape ``_screenshot_still_coming`` already has on the report
    path, asked of a comment — and it exists for the same irreversible loss.
    The files ride requests the client cannot start until it holds the
    comment's 201, and ``external_comment_id`` takes the row out of the send
    queue for good: a send that lands in that gap reaches the tracker naming
    pictures that are not there and never can be.

    **Nothing here sends.** The sender for these files is step 3; what step 2
    owes it is a precondition that is already true and already tested when it
    arrives.
    """

    def _repo(self, monkeypatch, *, landed=0, filed=True, raises=False):
        class _Repo:
            def get(self, issue_id):
                return {"id": issue_id, "external_key": "TEAG-1" if filed else None, "external_error": None}

            def count_uploads(self, comment_id):
                if raises:
                    raise RuntimeError("database is unreachable")
                return landed

            def latest_upload_at(self, comment_id):
                return None

            def oldest_pending_comment_id(self, issue_id):
                return None

            @contextlib.contextmanager
            def claim_comment_delivery(self, comment_id):
                yield True

            def get_comment(self, comment_id):
                return {"id": comment_id, "external_comment_id": None, "external_error": None}

            def list_comment_uploads(self, comment_id):
                # Step 3's phase 1 reads the files it owes; none are rows
                # here, since what this class pins is the deferral before it.
                return []

            def mark_comment_external(self, comment_id, *, external_comment_id, issue_key=None):
                self.marked = (comment_id, external_comment_id)
                return True

            def mark_uploads_left_out(self, comment_id, *, named, error):
                return 0

        monkeypatch.setattr(sender, "_repo", lambda: _Repo())

    def _aged(self, comment, *, seconds_old: float):
        """Age the comment rather than the clock: the deadline is measured
        from ``created_at`` and nothing else reads it."""
        from datetime import timedelta

        return {**comment, "created_at": datetime.now(UTC) - timedelta(seconds=seconds_old)}

    def test_a_comment_expecting_files_that_have_not_landed_is_not_sent(self, monkeypatch):
        self._repo(monkeypatch, landed=0)
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))
        comment = self._aged(_comment(attachments_expected=2), seconds_old=5)
        assert sender._deliver_comment(comment) is False
        assert sent == {}, "nothing may reach the tracker while its files are still coming"

    def test_it_goes_once_every_file_has_landed(self, monkeypatch):
        self._repo(monkeypatch, landed=2)
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120389"}))
        comment = self._aged(_comment(attachments_expected=2), seconds_old=5)
        assert sender._deliver_comment(comment) is not False
        assert sent, "with the files in hand there is nothing left to wait for"

    def test_the_wait_is_bounded(self, monkeypatch):
        """A tab closed mid-upload must cost the reporter their picture, not
        their words: past the deadline the comment goes with whatever
        landed."""
        self._repo(monkeypatch, landed=0)
        comment = self._aged(_comment(attachments_expected=1), seconds_old=sender._SCREENSHOT_GIVE_UP_SECONDS + 1)
        assert sender._uploads_still_coming(comment, sender._repo()) is False

    def test_a_comment_expecting_nothing_never_waits(self, monkeypatch):
        """The default on every non-web caller — CLI, MCP, admin CLI — all of
        which post ``{body}`` alone. A deferral here would hold back every
        comment Agnes has ever sent."""
        self._repo(monkeypatch, landed=0)
        assert sender._uploads_still_coming(_comment(), sender._repo()) is False
        assert sender._uploads_still_coming(_comment(attachments_expected=0), sender._repo()) is False

    def test_an_unreadable_count_sends_rather_than_stranding_the_comment(self, monkeypatch):
        """Same direction every other guard in this module leans: the cost of
        sending a comment early is a missing picture, the cost of deferring
        for ever is the reporter's words never reaching support at all."""
        self._repo(monkeypatch, landed=0, raises=True)
        comment = self._aged(_comment(attachments_expected=1), seconds_old=5)
        assert sender._uploads_still_coming(comment, sender._repo()) is False

    def test_an_unreadable_count_holds_a_comment_with_no_words(self, monkeypatch):
        """The other direction, for the one comment it does not suit: with no
        words, sending means being stamped as having nothing to send, so a
        blip would cost the whole message. It waits, inside the window."""
        self._repo(monkeypatch, landed=0, raises=True)
        comment = self._aged(_comment(body="", attachments_expected=1), seconds_old=5)
        assert sender._uploads_still_coming(comment, sender._repo()) is True

    def test_an_unreadable_timestamp_does_not_hold_the_comment_hostage(self, monkeypatch):
        self._repo(monkeypatch, landed=0)
        comment = _comment(attachments_expected=1, created_at="not a datetime")
        assert sender._uploads_still_coming(comment, sender._repo()) is False


# ---------------------------------------------------------------------------
# Step 3: the files a reporter attached go up BEFORE the comment that names them
# ---------------------------------------------------------------------------


def _upload(**over):
    base = {
        "id": "9f2c" + "0" * 28,
        "comment_id": "isc_c1",
        "issue_id": "iss_abc123",
        "filename": "console.png",
        "media_type": "image/png",
    }
    return {**base, **over}


@pytest.fixture
def _stored(tmp_path, monkeypatch):
    """Put an upload's bytes where the upload route would have."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    def _put(upload, data=b"\x89PNG\r\n\x1a\nbytes"):
        from app.api.issues import upload_dir

        target = upload_dir(upload["issue_id"])
        target.mkdir(parents=True, exist_ok=True)
        (target / upload["id"]).write_bytes(data)
        return data

    return _put


class TestPhaseOneCarriesOneFile:
    """``op: "comment_attachment"``, as the receiver shipped it."""

    def test_the_payload_is_the_contract_shape(self, monkeypatch, _stored):
        import base64

        up = _upload()
        data = _stored(up)
        sent = _capture(
            monkeypatch,
            _FakeResponse(
                200, {"ok": True, "issue_key": "SUP-7", "external_attachment_id": "26872", "replayed": False}
            ),
        )

        result = sender.post_comment_attachment(up)

        assert result.ok and result.external_id == "26872"
        body = sent["json"]
        assert body["contract_version"] == sender.CONTRACT_VERSION
        assert body["op"] == "comment_attachment"
        assert body["issue_id"] == "iss_abc123"
        assert body["comment_id"] == "isc_c1"
        # Agnes's own id — what the receiver is idempotent on — not Jira's.
        assert body["attachment"]["id"] == up["id"]
        assert body["attachment"]["filename"] == "console.png"
        assert body["attachment"]["content_type"] == "image/png"
        assert base64.b64decode(body["attachment"]["data_base64"]) == data

    def test_a_legacy_raw_name_still_sends(self, monkeypatch, _stored):
        """A row step 2's route wrote before names were normalized can carry a
        separator, which the receiver refuses permanently. The sender runs the
        same rule the route now applies, so the file still crosses — under
        exactly the name a freshly uploaded one would have."""
        from app.api.issues import normalize_upload_filename

        up = _upload(filename="logs/2026\\run.txt")
        _stored(up)
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_attachment_id": "26872"}))

        assert sender.post_comment_attachment(up).ok
        assert sent["json"]["attachment"]["filename"] == normalize_upload_filename("logs/2026\\run.txt")
        assert sent["json"]["attachment"]["filename"] == "logs_2026_run.txt"

    def test_an_id_that_is_not_digits_is_refused_for_good(self, monkeypatch, _stored):
        """``op: "comment"`` refuses any ``attachment_ids`` entry that is not
        1 to 128 digits, permanently, so recording one would strand the
        COMMENT. And retrying cannot help: the receiver replays the same id
        for the same upload."""
        up = _upload()
        _stored(up)
        _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_attachment_id": "att-26872"}))

        result = sender.post_comment_attachment(up)

        assert not result.ok and result.permanent_error

    def test_digits_means_ascii_digits(self, monkeypatch, _stored):
        """The receiver's check is JavaScript's ``\\d``, which is ASCII only;
        Python's is not, so "digits" has to be spelled out here."""
        up = _upload()
        _stored(up)
        _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_attachment_id": "\u0663\u0664"}))

        assert not sender.post_comment_attachment(up).ok

    def test_bytes_gone_from_disk_are_permanent(self, monkeypatch, _stored):
        """Agnes is the only place those bytes ever were; no retry brings
        them back."""
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_attachment_id": "1"}))

        result = sender.post_comment_attachment(_upload())

        assert result.permanent_error and not result.ok
        assert sent == {}, "nothing to send, so nothing may be sent"

    def test_an_id_that_could_address_another_path_is_refused_before_reading(self, monkeypatch, _stored):
        """§6: the id is re-validated where it is appended to a directory,
        rather than trusted because another module minted it."""
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_attachment_id": "1"}))

        result = sender.post_comment_attachment(_upload(id="../../state/system"))

        assert result.permanent_error
        assert sent == {}


class TestPhaseTwoNamesTheFiles:
    def test_the_comment_names_the_tracker_ids(self, monkeypatch):
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

        sender.post_comment(_comment(), attachment_ids=["26872", "26873"])

        assert sent["json"]["comment"]["attachment_ids"] == ["26872", "26873"]

    def test_a_comment_with_no_words_sends_an_empty_body(self, monkeypatch):
        """A reply that is only a file: the receiver accepts ``""`` when
        ``attachment_ids`` names one, and nothing here pads it with words."""
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

        sender.post_comment(_comment(body=""), attachment_ids=["26872"])

        assert sent["json"]["comment"]["body"] == ""
        assert sent["json"]["comment"]["attachment_ids"] == ["26872"]

    def test_no_files_means_no_key(self, monkeypatch):
        """Absent means none on the receiver, and it is the shape every
        comment carried before this change."""
        sent = _capture(monkeypatch, _FakeResponse(200, {"ok": True, "external_comment_id": "120388"}))

        sender.post_comment(_comment())

        assert "attachment_ids" not in sent["json"]["comment"]

    def test_dropped_ids_come_back_on_the_result(self, monkeypatch):
        _capture(
            monkeypatch,
            _FakeResponse(200, {"ok": True, "external_comment_id": "120388", "dropped_attachment_ids": ["26873"]}),
        )

        result = sender.post_comment(_comment(), attachment_ids=["26872", "26873"])

        assert result.ok
        assert result.dropped_attachment_ids == ("26873",)

    def test_numeric_dropped_ids_are_not_thrown_away(self, monkeypatch):
        _capture(
            monkeypatch,
            _FakeResponse(200, {"ok": True, "external_comment_id": "120388", "dropped_attachment_ids": [26873]}),
        )

        result = sender.post_comment(_comment(), attachment_ids=["26873"])

        assert result.dropped_attachment_ids == ("26873",)

    def test_a_malformed_dropped_list_is_not_believed_into_a_crash(self, monkeypatch):
        _capture(
            monkeypatch,
            _FakeResponse(200, {"ok": True, "external_comment_id": "120388", "dropped_attachment_ids": "26873"}),
        )

        result = sender.post_comment(_comment(), attachment_ids=["26873"])

        assert result.ok and result.dropped_attachment_ids == ()


class TestTheOneFilenameRule:
    """``normalize_upload_filename``: the single rule for what a reporter's
    file is called, applied where the name enters and again where it leaves.

    Its target is the receiver's own refusals (``parseAttachment``): a path
    separator, a blank name, a name over 1,000 characters. Each is
    ``invalid_payload``, which is permanent, so any of them reaching the wire
    strands the file behind ``external_error``. Replaced, never refused: a
    refusal at upload costs the reporter their file over a character they may
    not have typed.
    """

    def _rule(self, raw):
        from app.api.issues import normalize_upload_filename

        return normalize_upload_filename(raw)

    def test_separators_become_underscores(self):
        assert self._rule("logs/2026\\run.txt") == "logs_2026_run.txt"

    def test_control_characters_become_underscores(self):
        """Not one of the receiver's refusals, but it builds a multipart
        header from the name and strips only CR and LF; a NUL or a tab is a
        header the tracker may answer with a permanent ``jira_rejected``."""
        assert self._rule("a\x00b\tc\x7fd.png") == "a_b_c_d.png"

    def test_a_normal_name_is_untouched(self):
        for name in ("console.png", "Screenshot 2026-09-23 at 10.14.03.png", "résumé (final).pdf", "日本語.txt"):
            assert self._rule(name) == name

    def test_it_is_idempotent(self):
        for raw in ("a/b\\c.png", "x\x00y", "  padded.txt  ", "console.png"):
            once = self._rule(raw)
            assert self._rule(once) == once

    def test_it_never_produces_a_blank_name(self):
        """Blank is one of the receiver's refusals."""
        assert self._rule("   ").strip()
        assert self._rule("").strip()

    def test_length_is_the_routes_rule_not_this_ones(self):
        """The route refuses over 255 before storing, far inside the
        receiver's 1,000; this function does not truncate behind its back."""
        assert self._rule("x" * 300) == "x" * 300
