"""Outbound half of the support mirror: file a report, send a reply.

The counterpart to ``app/api/support.py``, which receives. This module puts
this instance's issue reports onto a configured external tracker; that one
applies the tracker's changes back.

Vendor-neutral throughout (``CONTRIBUTING.md`` -> "Vendor-agnostic public
repo"): a configured endpoint and a shared secret, never a named product.
Every field on the wire is ``issue``/``comment``/``external_*`` for the same
reason — the comment-id field was renamed on the tracker side specifically so
this file would not have to say a vendor's name to read it.

**Two layers, deliberately.** ``post_file`` / ``post_comment`` do HTTP and
nothing else — no database, no marking — which is what makes their failure
classification testable on its own. ``deliver_report`` / ``deliver_comment``
read the row, call them, and record the outcome. Both callers use the second
layer: the write paths schedule it as a ``BackgroundTasks`` job so delivery is
not gated on a worker tick, and the ``support-sync`` worker calls exactly the
same function for whatever the immediate attempt did not finish. One code
path, two triggers — a worker that re-implemented the send would drift from
it.

**There is no queue table. The absence of a delivery marker IS the queue**, so
what this module records is the whole retry mechanism:

* Success -> ``external_key`` / ``external_comment_id``. The row leaves the
  queue, and the local Resolve is refused from here because the tracker now
  owns the report's status (``app/api/issues.py``).
* A PERMANENT failure -> ``external_error``. The row leaves the queue too, and
  only a human puts it back.
* Anything else -> nothing is written. The row stays in the queue and the next
  tick tries again.

Re-sending is safe because the receiving side keys idempotency on the Agnes
id: a crash between a successful call and recording its result re-sends and
gets a replay with the same identifiers, not a duplicate on the tracker.

**Classification is asymmetric because the two mistakes do not cost the
same.** Marking a transient failure permanent strands a report that nothing
will ever retry; failing to mark a permanent one costs one wasted request per
tick. So ``external_error`` is reserved for answers that cannot succeed on a
retry, and an auth failure is explicitly NOT one of them — see
``_classify``.
"""

from __future__ import annotations

import atexit
import base64
import logging
import re
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from threading import Lock
from typing import Any, BinaryIO

import httpx

from app import support_config
from app.services.issue_responders import TRIAGE_CONTEXT_KEYS, triage_context
from app.version import build_tag
from src.issue_privacy import withheld_from_tracker
from src.issue_triage import held_from_tracker, key_released
from src.models.issue_reports import (
    ATTACHMENT_ID_RE,
    OUTBOUND_AUTHOR_KINDS,
    TRACKER_ATTACHMENT_ID_RE,
    WIRE_UPLOAD_MAX_BYTES,
)

logger = logging.getLogger(__name__)

RESTRICTED_WITHHELD = (
    "withheld: reports from session analysis or a transcript or audit log page stay inside the instance "
    "while super admin mode is on, and session analysis reports without conversation links follow "
    "support.session_analysis_reports"
)

#: The contract this instance speaks outbound. Matches the receiver's own
#: ``CONTRACT_VERSION``; they are the two directions of one agreement.
#:
#: **Do not bump this to force a peer to support a new field.** It was
#: proposed for the comment author in review on #2719 (2026-09-22) and it is
#: the wrong lever, measured rather than argued: the receiver refuses an
#: unrecognised version with ``unsupported_version``, which it marks
#: ``retryable: false``, which ``_classify`` turns into ``external_error``.
#: So a bump against a peer that has not caught up does not hold back the one
#: new thing — it permanently strands EVERY comment on the instance, the
#: reporter's included, each needing a human to clear it. That trades a
#: bounded misattribution for unbounded, silent comment loss.
#:
#: A new optional field rides this version. That is the shape the receiver was
#: built for: an absent optional field was always a supported payload, which
#: is how ``kind`` and ``reporter.display_name`` were retired.
CONTRACT_VERSION = 1

#: Bounded so a hung tracker cannot pin a worker thread or a background task.
#: Generous enough for the file call, which creates a ticket and may upload an
#: attachment on the far side.
_TIMEOUT_SECONDS = 30.0

_ERROR_CODE_RE = re.compile(r"[a-z0-9_]{1,64}")
_BUILD_TAG_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")

#: How long a report that expects a screenshot is held back from the queue.
#: The upload is a separate request the client makes right after its 201, so
#: this is generous for a slow link and still bounded — past it the report is
#: filed WITHOUT the attachment, because a report support never sees is worse
#: than one whose screenshot is missing.
_SCREENSHOT_GIVE_UP_SECONDS = 900
SCREENSHOT_ACCEPT_SECONDS = _SCREENSHOT_GIVE_UP_SECONDS - 60

_IMMEDIATE_SEND_GRACE_SECONDS = 120

#: Backoff after a transient failure. The first retry is quick because most
#: transient failures are brief; the cap stops a permanently-unreachable
#: tracker from being retried every tick for ever. Neither number is a
#: delivery guarantee — the schedule only decides who goes FIRST.
_BACKOFF_BASE_SECONDS = 60
_BACKOFF_MAX_SECONDS = 6 * 3600

RETRY_SOON_KEY = "support-sync:soon"
RETRY_SOON_DEFER_SECONDS = _BACKOFF_BASE_SECONDS

_retries_wanted: ContextVar[list[datetime] | None] = ContextVar("support_retries_wanted", default=None)

#: **There is no status fallback, and that is the point.** A report leaves the
#: queue permanently only when the tracker EXPLICITLY said so — its error
#: contract carries ``{"ok": false, "error": <code>, "retryable": <bool>}`` on
#: every refusal it authors, so a 4xx with no such body is evidence the peer
#: is not the tracker at all: a mistyped ``AGNES_SUPPORT_INTAKE_URL`` hitting
#: somebody's web server, a WAF, a proxy. Reading a status table there would
#: stamp ``external_error`` on the entire backlog on the first tick after a
#: typo — the identical blast radius this module refuses to accept for a bad
#: secret, arriving through the URL instead.
#:
#: Cost of the other direction: a genuinely malformed payload the tracker
#: rejects without a body is retried for ever, logged each time. This note
#: used to call that "one wasted request", which was true per tick and wrong
#: at scale — the window is ordered with a LIMIT, so before
#: ``next_attempt_at`` existed enough such reports held the head of the queue
#: and nothing behind them was ever attempted. The backoff is what keeps the
#: cost proportional to the mistake: a report nobody can deliver is retried
#: ever more rarely instead of crowding out the ones that would succeed.


@dataclass(frozen=True)
class SendResult:
    """What one send attempt means for the row that triggered it.

    An id -> record it. ``permanent_error`` set -> record that and stop
    retrying. Neither -> write nothing and let the queue hold the row.

    ``ok`` is DERIVED rather than stored: success means "we hold an
    identifier to record", and the two cannot disagree. A separate boolean
    made ``SendResult(external_id=None)`` expressible, which reads as
    delivered and records nothing -- the one shape that loses a report
    silently.
    """

    external_id: str | None = None
    permanent_error: str | None = None
    #: Whether a request was actually made. ``False`` means this module
    #: declined to send at all — no tracker configured, or a URL it refused —
    #: which is NOT a failure of the row and must not count as an attempt.
    #: Backing off on it would make an unconfigured instance accumulate
    #: retry delay on reports it is never going to send, and a
    #: misconfigured one push its whole backlog into the future while the
    #: operator fixes a typo. Defaults to ``True`` so anything that reached
    #: the wire, including every test stub, counts.
    attempted: bool = True
    #: The files a successful ``op: "comment"`` named that the tracker did
    #: NOT draw into it (``dropped_attachment_ids``). Empty on every other
    #: operation and on the ordinary comment.
    dropped_attachment_ids: tuple[str, ...] = ()
    #: An upload removed since the queue read it (the uploader deleted it, or
    #: support removed it), so nothing was sent and nothing ever will be. Not
    #: a failure of the file and not a reason to hold its comment, which goes
    #: without it — unlike a plain ``attempted=False``, which defers it.
    withdrawn: bool = False
    failure: str | None = None
    retry_after_seconds: float | None = None
    before_routing_ids: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return self.external_id is not None


_client_lock = Lock()
_shared_client: httpx.Client | None = None


def _client() -> httpx.Client:
    """One process-wide, SSRF-guarded client.

    Built through ``src/net/ssrf_safe_client.build_client`` rather than a bare
    ``httpx.post``, so this destination gets the same DNS-rebinding-safe,
    redirect-revalidating transport as every other outbound fetch instead of
    a per-module egress posture.

    Shared because ``httpx.post`` builds a throwaway client per call and the
    dominant cost is loading the CA bundle — measured at ~12 ms here, which a
    worker tick draining up to 150 sends would pay 150 times, alongside 150
    fresh TLS handshakes to one host. Same pattern as
    ``src/marketplace_asset_mirror.py``.

    **``https_only=True``, matching the only other credential-carrying egress
    in this codebase** (``connectors/mcp/oauth_client.py``: "must never
    downgrade to cleartext, even mid-redirect-chain"). Every request this
    client makes carries a >=32-character bearer secret, and the flag rejects
    a plain ``http://`` scheme on the initial request AND on every redirect
    hop — which is the half ``_refuse_cleartext`` below cannot check, because
    a redirect target is not the configured URL.
    """
    global _shared_client
    with _client_lock:
        if _shared_client is None:
            from src.net.ssrf_safe_client import build_client

            _shared_client = build_client(timeout=_TIMEOUT_SECONDS, https_only=True)
        return _shared_client


def close_client() -> None:
    """Close the pooled client and clear the slot. Safe to call twice.

    Registered with :mod:`atexit`, the same lifecycle ``cli/client.py``'s
    shared client has. Without it the connection pool is only ever released by
    the process dying, which is fine for a server and not fine for a test
    suite that builds and discards app lifespans: each one strands a pool of
    open sockets.
    """
    global _shared_client
    with _client_lock:
        if _shared_client is not None:
            try:
                _shared_client.close()
            except Exception:  # shutdown must not raise
                logger.debug("closing the support client failed; the process is going away anyway", exc_info=True)
            _shared_client = None


atexit.register(close_client)


def _redact(url: str) -> str:
    """``scheme://host`` only, via the one implementation of that rule.

    An intake URL can carry a token in its PATH — a hosted web trigger does
    exactly that — so the path is as sensitive as the bearer token and must
    never reach a log. Imported rather than re-derived: this is a
    security-relevant rule, and a second copy is a second thing to keep
    correct.
    """
    from services.telegram_bot.sender import _redact_url

    return _redact_url(url)


def _iso(value: datetime | None) -> str | None:
    """An ISO-8601 timestamp WITH an offset, or ``None``.

    Narrow on purpose. These come from ``timestamptz`` columns and are always
    aware; the earlier string passthrough and ``str()`` fallback could each
    emit a value with NO offset, which is exactly what this function promises
    never to do and what the receiving side refuses. Anything else now raises
    rather than sending an ambiguous instant.
    """
    if value is None:
        return None
    if not isinstance(value, datetime):
        # Named, and a TypeError rather than the AttributeError a bare
        # `.tzinfo` would raise: this runs inside a batch drain, so the
        # message is what tells whoever reads the log which field was wrong.
        raise TypeError(f"expected a datetime for the outbound payload, got {type(value).__name__}")
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def _retry_after_seconds(value: str | None) -> float | None:
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.isascii() and raw.isdigit():
        return float(raw)
    try:
        when = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _classify(status: int, body: Any, url: str, op: str, retry_after: float | None = None) -> SendResult:
    """Turn a non-2xx answer into a retry decision.

    **Only an explicit ``retryable: false`` is permanent.** The tracker states
    its intent on every refusal it authors, so inferring from the status
    number would both second-guess a peer that already answered and mistake a
    stranger's 404 for the tracker's. See ``_PERMANENT_*`` note above.

    **An auth failure is retried even if the tracker calls it permanent.** It
    marks ``unauthorized`` non-retryable, reasonably from where it sits: the
    secret it was handed does not resolve. From here the blast radius decides
    — a wrong or not-yet-registered secret rejects EVERY report on the
    instance, so honoring that flag would walk the whole queue stamping
    ``external_error``, and the operator who then fixed the secret would be
    left with a silent backlog. The tracker's own file makes exactly this
    argument about a stale permission set; it simply does not apply it to its
    own 401.
    """
    if status in (401, 403):
        logger.error(
            "support %s rejected with %s — check AGNES_SUPPORT_INTAKE_SECRET (host %s). "
            "Left in the queue on purpose: this is instance configuration, not the report.",
            op,
            status,
            _redact(url),
        )
        return SendResult(failure=f"{status} unauthorized")

    retryable = body.get("retryable") if isinstance(body, dict) else None
    if retryable is False:
        code = body.get("error") if isinstance(body, dict) else None
        detail = f"{status} {code}" if code else str(status)
        logger.warning("support %s refused permanently: %s (host %s)", op, detail, _redact(url))
        return SendResult(permanent_error=f"{detail} from support intake", failure=_failure(status, body))
    if status == 429:
        logger.warning(
            "support %s rate limited (host %s)%s; will retry",
            op,
            _redact(url),
            f", retry after {retry_after:.0f}s" if retry_after is not None else "",
        )
        return SendResult(failure="429 rate limited", retry_after_seconds=retry_after)
    if retryable is None and 400 <= status < 500:
        # A 4xx carrying no contract body: most likely not the tracker.
        logger.error(
            "support %s got %s with no tracker error body (host %s) — is AGNES_SUPPORT_INTAKE_URL right? "
            "Retrying rather than stranding the report.",
            op,
            status,
            _redact(url),
        )
        return SendResult(failure=f"{status} without a tracker error body")
    logger.warning("support %s failed with %s; will retry (host %s)", op, status, _redact(url))
    return SendResult(failure=_failure(status, body), retry_after_seconds=retry_after)


def _failure(status: int, body: Any) -> str:
    code = body.get("error") if isinstance(body, dict) else None
    return f"{status} {code}" if isinstance(code, str) and _ERROR_CODE_RE.fullmatch(code) else str(status)


def _refuse_cleartext(url: str, *, op: str) -> bool:
    """Whether this URL may carry the bearer secret. ``False`` = do not send.

    The client is built ``https_only=True``, so a cleartext URL would be
    refused by the transport anyway — but it would surface as the generic
    "could not reach the tracker" of :func:`_post`'s transport handler, which
    is exactly the wrong thing to tell an operator whose problem is a typo in
    a scheme. This says what is wrong and names the variable to fix.

    **Retryable, and nothing is stamped.** The fix is a configuration change,
    after which the queued reports must still go — stamping ``external_error``
    would strand the whole backlog behind a typo, the same blast radius
    ``_classify`` refuses to accept for a bad secret.
    """
    if support_config.intake_url_is_usable(url):
        # The predicate lives in `support_config` so that `outbound_gap`,
        # which REPORTS why nothing is sent, and this, which declines to send,
        # cannot disagree about what a usable URL is.
        return True
    logger.error(
        "support %s refused: AGNES_SUPPORT_INTAKE_URL is not https (scheme %r). "
        "The intake secret would go out in cleartext, so nothing was sent. "
        "Nothing is stamped — fix the URL and the queue drains on the next tick.",
        op,
        url.split("://", 1)[0] if "://" in url else "<none>",
    )
    return False


def _headers(secret: str) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {secret}", "Content-Type": "application/json"}
    tag = build_tag()
    if tag != "unknown" and _BUILD_TAG_RE.fullmatch(tag):
        headers["X-Agnes-Build"] = tag
    return headers


def _post(payload: dict[str, Any], *, op: str) -> dict[str, Any] | SendResult:
    """POST one operation: the response body, or the failure to report.

    A union rather than a ``(body, failure)`` pair -- the pair encoded
    "exactly one of these is None" in a shape no type checker narrows, so
    both callers had to assert it back.

    The secret rides the ``Authorization`` header, never the URL: a query
    string lands in every access log between here and the tracker
    (``CONTRIBUTING.md`` -> security invariants).
    """
    url, secret = support_config.intake_url(), support_config.intake_secret()
    if not url or not secret:
        # Not an error: an instance that configures no tracker simply does
        # not mirror. Silent by design — logging per report would fill the
        # log of every instance that has never turned this on.
        return SendResult(attempted=False)
    if not _refuse_cleartext(url, op=op):
        return SendResult(attempted=False)

    # NOT gated on AGNES_REMOTE_ATTACH_HOST_ALLOWLIST, deliberately, though
    # `conversation-export` does exactly that for its own endpoint. That list
    # authorizes shipping WAREHOUSE credentials into a DuckDB ATTACH, and
    # `src/orchestrator_security.py` is explicit that consumer classes must
    # not share membership by accident — it gave semantic-git sources their
    # own list rather than reuse this one. Borrowing it here would mean an
    # operator has to authorize the support tracker's host for warehouse
    # credential egress to turn support on, and that every instance which has
    # pinned the list (the whole point of the control) silently stops
    # mirroring. If this destination needs an allowlist it needs its own;
    # DNS-rebinding and redirect safety already come from the client above.
    try:
        resp = _client().post(
            url,
            json=payload,
            headers=_headers(secret),
        )
    except Exception:  # noqa: BLE001 - every transport failure is retryable
        logger.warning("support %s could not reach the tracker (host %s); will retry", op, _redact(url))
        return SendResult(failure="tracker unreachable")

    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - an answer that is not JSON carries no intent
        body = None

    if not (200 <= resp.status_code < 300):
        return _classify(resp.status_code, body, url, op, _retry_after_seconds(resp.headers.get("Retry-After")))
    if not isinstance(body, dict):
        # A success that is not a JSON object is not a delivery: a proxy's
        # HTML "OK" page would otherwise be read as a filed report.
        logger.warning("support %s got a non-object success (host %s); will retry", op, _redact(url))
        return SendResult(failure=f"{resp.status_code} answer is not a JSON object")
    return body


def post_changes(request: dict[str, Any]) -> dict[str, Any] | SendResult:
    return _post(request, op="changes")


def _delivered_id(answer: dict[str, Any] | SendResult, field: str, *, op: str, ref: str) -> SendResult:
    """Read the identifier a successful send must carry, or refuse.

    An answer with no identifier is NOT a delivery. For a comment that id is
    the echo guard, so recording success without it means the next inbound
    push re-imports the comment and the reporter sees their own words twice;
    for a report it means the row leaves the queue unfiled for ever.

    Retryable rather than permanent: the likeliest cause is a tracker
    deployment still emitting the field under an older name, which a redeploy
    fixes — see the support-intake TODO, "Deploy ordering between the two
    repos".
    """
    if isinstance(answer, SendResult):
        return answer
    value = str(answer.get(field) or "").strip()
    if not value:
        logger.warning("support %s returned no %s for %s; will retry", op, field, ref)
        return SendResult()
    return SendResult(external_id=value)


def _screenshot_bytes(row: dict[str, Any]) -> bytes | None:
    """The reporter's screenshot, if one was attached and still on disk.

    The path comes from ``app/api/issues.py::_screenshot_dir``, which owns
    both the on-disk layout and its containment check — re-deriving it here
    would encode the layout twice and fail silently the day it moves.

    Best effort by design: a missing or unreadable file must not stop the
    report reaching support. The local cap (3 MiB, ``app/api/issues.py``) is
    already below the tracker's own limit, so no size check is duplicated
    here — the upload side cannot produce one too large for the far side.
    """
    if not row.get("screenshot_path") or withheld_from_tracker(row):
        return None
    try:
        from app.api.issues import _screenshot_dir

        path = _screenshot_dir(str(row["id"])) / "screenshot.png"
        return path.read_bytes() if path.is_file() else None
    except Exception:  # noqa: BLE001 - a screenshot is never worth failing the send
        logger.warning("could not read screenshot for issue %s; filing without it", row.get("id"))
        return None


def post_file(row: dict[str, Any], before_routing: dict[str, Any] | None = None) -> SendResult:
    """File one report on the tracker. Returns its key on success."""
    context = {k: v for k, v in (row.get("context_json") or {}).items() if k not in TRIAGE_CONTEXT_KEYS}
    if row.get("page_url"):
        context["page_url"] = row["page_url"]
    context.update(_triage_lines(row))
    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "op": "file",
        "issue": {
            "id": row["id"],
            "number": row.get("number"),
            "title": row.get("title"),
            "body": row.get("body"),
            # No `kind`. The receiver never mapped it to anything — there is no
            # kind-to-request-type mapping — and all it did was head the
            # ticket's context blob with `kind: <value>`, which with the picker
            # gone would have read `kind: bug` above every feature request. The
            # classification that counts is the one triage applies there, and it
            # comes back as `external_category` (#2637). No CONTRACT_VERSION
            # bump: the field was always read with an optional-string reader, so
            # its absence has always been a supported shape, and the receiver
            # now accepts-and-ignores the key the way it does
            # `reporter.display_name`.
            "source_surface": row.get("source_surface"),
            "created_at": _iso(row.get("created_at")),
        },
        # Can be null on a CLI or MCP report, which means the tracker raises
        # no customer account and sends no mail. Never substitute another
        # address: the alternative is mailing somebody else's ticket to them.
        "reporter": {"email": row.get("created_by_email")},
        "context": context,
    }
    shot = _screenshot_bytes(row)
    if shot:
        payload["attachment"] = {
            "filename": "screenshot.png",
            "content_type": "image/png",
            "data_base64": base64.b64encode(shot).decode("ascii"),
        }
    if before_routing is not None:
        payload["before_routing"] = before_routing

    answer = _post(payload, op="file")
    result = _delivered_id(answer, "issue_key", op="file", ref=row["id"])
    if not result.ok or before_routing is None or not isinstance(answer, dict):
        return result
    rendered = answer.get("before_routing_ids")
    if not isinstance(rendered, list):
        return result
    listed = {str(i) for i in rendered}
    ids = tuple(comment["id"] for comment in before_routing["comments"] if comment["id"] in listed)
    return replace(result, before_routing_ids=ids)


def _before_routing(repo: Any, issue_id: str) -> dict[str, Any] | None:
    held = repo.held_conversation(issue_id)
    if held is None:
        return None
    comments = [
        {
            "id": comment["id"],
            "body": comment["body"],
            **_author_fields(comment),
            "automated": bool(comment["automated"]),
        }
        for comment in held["comments"]
    ]
    return {"connector": held["connector"], "comments": comments}


def _outbound_body(comment: dict[str, Any], link_lines: Sequence[str]) -> Any:
    if not link_lines:
        return comment.get("body")
    links = "\n".join(link_lines)
    return f"{links}\n\n{comment['body']}" if _has_words(comment) else links


def post_comment(
    comment: dict[str, Any], attachment_ids: Sequence[str] = (), link_lines: Sequence[str] = ()
) -> SendResult:
    """Send one comment written here. Returns the tracker's comment id.

    **The author rides the payload**, since 2026-09-22, because the receiver
    puts a line above the body saying whose words these are and it used to
    build that line from the reporter alone. An admin's reply sent without it
    reaches the ticket under the reporter's name, which is why the queue
    refused to send one until the field existed.

    **Nothing in the protocol proves the peer reads it, and that is accepted
    rather than overlooked.** A receiver on the old code answers 200 and drops
    the fields, so an admin reply sent during a deploy window lands under the
    reporter's name and the recorded id takes it out of the queue for good; no
    later deploy repairs that comment. What protects it is release order, the
    peer being deployed first, which is written in the changelog fragment and
    in that repo's own notes. Two things make coordination proportionate here:
    a version bump makes it strictly worse (see ``CONTRACT_VERSION``), and a
    capability handshake needs a new response field plus somewhere durable to
    remember the answer, for a peer that is one deployment rather than a
    fleet. The blast radius if the order is inverted is one customer-side
    person's name on another customer-side person's words, for the length of
    the window -- not this side's name on theirs, which is the failure the
    whole change exists to prevent and which stays impossible either way.

    ``author_display_name`` is what this row holds, and for a comment written
    here that is the author's email: ``author_display_name`` is the tracker's
    name for a synced comment and is null for a local one. The receiver falls
    back to a neutral phrase when it is null, so nothing depends on it.

    **The chain stops at the email, where ``/me/issues`` goes on to
    ``author_id``.** That page is naming someone to a reader who shares the
    instance with them, and an id is better than a dash. This names someone
    on a support ticket, where an opaque local id says less than the
    receiver's own "An Agnes administrator".

    **Sending the email at all is a decision, and it is this one.** Null was
    available and would have exported nothing, at the cost of every admin
    reply on the ticket reading "An Agnes administrator": support could not
    tell two of them apart, could not address anyone by name, and would be
    answering a thread whose other side is anonymous. The reporter's own
    address already crosses on the file operation, so this is the same
    disclosure to the same configured, secret-authenticated endpoint, made by
    someone who chose to reply on a ticket that instance opened with support.
    What does NOT cross is any claim about who employs them: the line reads
    "(Agnes admin)", a role on this instance, and never a company.

    The kind is sent for a reporter too, not only for an admin. The receiver
    reads an absent one as ``reporter``, so the two are equivalent on the wire
    and the explicit one says what it means.

    ``attachment_ids`` are the TRACKER's ids for files already sent with
    :func:`post_comment_attachment`, and the key is left off entirely when
    there are none: absent is what the receiver reads as "no files", and it is
    the shape every comment had before files existed.
    """
    body: dict[str, Any] = {
        "id": comment["id"],
        "body": _outbound_body(comment, link_lines),
        **_author_fields(comment),
    }
    if attachment_ids:
        body["attachment_ids"] = list(attachment_ids)
    payload = {"contract_version": CONTRACT_VERSION, "op": "comment", "issue_id": comment["issue_id"], "comment": body}
    answer = _post(payload, op="comment")
    result = _delivered_id(answer, "external_comment_id", op="comment", ref=comment["id"])
    if result.ok and isinstance(answer, dict):
        dropped = answer.get("dropped_attachment_ids")
        # Read defensively and never raised on: the comment HAS been posted,
        # and a malformed report about its pictures must not turn a delivery
        # into an exception that leaves it queued to be posted twice.
        if isinstance(dropped, list):
            # Strings on the wire today; a number is accepted too, since the
            # ids are numeric and a JSON encoder may one day say so.
            ids = tuple(str(d) for d in dropped if isinstance(d, str | int) and not isinstance(d, bool))
            result = replace(result, dropped_attachment_ids=ids)
    return result


def _author_fields(comment: dict[str, Any]) -> dict[str, Any]:
    return {
        "created_at": _iso(comment.get("created_at")),
        "author_kind": comment.get("author_kind"),
        "author_display_name": _author_name(comment),
    }


def _author_name(comment: dict[str, Any]) -> str | None:
    named = comment.get("author_display_name")
    if named:
        return str(named)
    if comment.get("author_kind") == "participant" and comment.get("author_id"):
        from src.repositories import users_repo

        user = users_repo().get_by_id(str(comment["author_id"]))
        if user and str(user.get("name") or "").strip():
            return str(user["name"]).strip()[:_WITHDRAW_BY_MAX_CHARS]
    return comment.get("author_email")


_PARTICIPANT_EMAIL_MAX_CHARS = 254
_PARTICIPANT_OUTCOME_MAX_CHARS = 64


def post_participant(send: dict[str, Any]) -> tuple[SendResult, str | None]:
    person: dict[str, Any] = {"email": str(send["email"])[:_PARTICIPANT_EMAIL_MAX_CHARS]}
    name = str(send.get("display_name") or "").strip()
    if name:
        person["display_name"] = name[:_WITHDRAW_BY_MAX_CHARS]
    if send["action"] == "remove" and send.get("external_participant_id"):
        person["external_participant_id"] = str(send["external_participant_id"])
    payload = {
        "contract_version": CONTRACT_VERSION,
        "op": "participant",
        "issue_id": send["issue_id"],
        "action": send["action"],
        "participant": person,
    }
    answer = _post(payload, op="participant")
    if isinstance(answer, SendResult):
        return answer, None
    outcome = _delivered_id(answer, "outcome", op="participant", ref=send["id"]).external_id
    if not outcome:
        return SendResult(), None
    external = str(answer.get("external_participant_id") or "").strip()[:_WITHDRAW_BY_MAX_CHARS] or None
    return SendResult(external_id=outcome[:_PARTICIPANT_OUTCOME_MAX_CHARS]), external


def _deliver_participant(send: dict[str, Any]) -> bool:
    if send["action"] != "remove" and withheld_from_tracker(send):
        return False
    repo = _repo()
    with repo.claim_participant_send(str(send["id"])) as won:
        if not won or not repo.participant_send_due(str(send["id"])):
            return False
        return _send_participant(send)


def _send_participant(send: dict[str, Any]) -> bool:
    result, external = post_participant(send)
    if result.ok and result.external_id:
        return bool(
            _repo().record_participant_send_answer(
                str(send["id"]), outcome=result.external_id, external_participant_id=external
            )
        )
    if result.permanent_error:
        _repo().mark_participant_send_error(str(send["id"]), error=result.permanent_error)
        return False
    if result.attempted:
        attempts = _repo().record_failed_participant_send(
            str(send["id"]), base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS
        )
        logger.info("support participant send %s failed transiently (attempt %d); backing off", send["id"], attempts)
        _retry_soon(attempts, result)
    return False


def send_pending_participants(*, issue_id: str | None = None, limit: int = 20, deadline: float | None = None) -> int:
    if not support_config.outbound_can_reach_tracker():
        return 0
    sent = 0
    for send in _repo().list_pending_participant_sends(limit=limit, issue_id=issue_id):
        if deadline is not None and time.monotonic() >= deadline:
            break
        if _guarded("participant", str(send["id"]), lambda send=send: _deliver_participant(send)):
            sent += 1
    return sent


def post_rebind(issue_id: str, from_key: str, issue_number: int, *, by: str | None = None) -> SendResult:
    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "op": "rebind",
        "issue_id": issue_id,
        "from_key": from_key,
        "issue_number": int(issue_number),
    }
    if by:
        payload["by"] = by
    return _delivered_id(_post(payload, op="rebind"), "issue_key", op="rebind", ref=issue_id)


_WITHDRAW_BY_MAX_CHARS = 255
_WITHDRAW_REASON_MAX_CHARS = 1000
_WITHDRAW_OUTCOME_MAX_CHARS = 64
_WITHDRAW_BY_FALLBACK = "an Agnes coordinator"
_WITHDRAW_REASON_FALLBACK = "Left the support tracker while it was being filed"


def post_withdraw(pending: dict[str, Any]) -> tuple[SendResult, str | None]:
    key = str(pending["external_key"])
    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "op": "withdraw",
        "issue_id": pending["issue_id"],
        "issue_number": int(pending["issue_number"]),
        "key": key,
        "by": (str(pending.get("actor_name") or "").strip() or _WITHDRAW_BY_FALLBACK)[:_WITHDRAW_BY_MAX_CHARS],
        "reason": (str(pending.get("reason") or "").strip() or _WITHDRAW_REASON_FALLBACK)[:_WITHDRAW_REASON_MAX_CHARS],
    }
    answer = _post(payload, op="withdraw")
    if isinstance(answer, SendResult):
        return answer, None
    outcome = _delivered_id(answer, "outcome", op="withdraw", ref=pending["issue_id"]).external_id
    if not outcome:
        return SendResult(), None
    issue_key = str(answer.get("issue_key") or "").strip()[:_WITHDRAW_BY_MAX_CHARS] or key
    return SendResult(external_id=issue_key), outcome[:_WITHDRAW_OUTCOME_MAX_CHARS]


def _deliver_withdraw(issue_id: str, pending: dict[str, Any] | None = None) -> bool:
    from src.repositories import issue_triage_repo

    triage = issue_triage_repo()
    pending = pending or triage.pending_withdrawal(issue_id)
    if pending is None:
        return False
    key = str(pending["external_key"])
    result, outcome = post_withdraw(pending)
    if result.ok and outcome:
        if not _repo().record_withdraw_answer(issue_id, key=key, outcome=outcome, answered_key=result.external_id):
            return False
        from src.audit_helpers import log_safe

        log_safe(
            user_id=None,
            action="issue.external_withdrawn",
            resource=issue_id,
            params={"external_key": key, "outcome": outcome},
        )
        from app.services.admin_queue_notify import request_refresh

        request_refresh()
        return True
    if result.permanent_error:
        triage.mark_withdraw_error(issue_id, key, error=result.permanent_error)
        return False
    if result.attempted:
        attempts = triage.record_failed_withdraw_send(
            issue_id, key, base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS
        )
        logger.info("support withdraw for %s failed transiently (attempt %d); backing off", issue_id, attempts)
        _retry_soon(attempts, result)
    return False


def deliver_withdraw(issue_id: str, pending: dict[str, Any] | None = None) -> bool:
    return _guarded("withdraw", issue_id, lambda: _deliver_withdraw(issue_id, pending))


def _relink_by(actor_name: Any) -> str | None:
    name = str(actor_name or "").strip()
    return name[:_WITHDRAW_BY_MAX_CHARS] if name and "@" not in name else None


def _deliver_relink(issue_id: str, pending: dict[str, Any] | None = None) -> bool:
    from src.repositories import issue_triage_repo

    triage = issue_triage_repo()
    pending = pending or triage.pending_relink(issue_id)
    if pending is None:
        return False
    from_key = str(pending["from_key"])
    result = post_rebind(issue_id, from_key, pending["issue_number"], by=_relink_by(pending.get("actor_name")))
    if result.ok and result.external_id:
        answered_key = result.external_id
        if not _repo().record_relink_answer(issue_id, from_key=from_key, answered_key=answered_key):
            return False
        from src.audit_helpers import log_safe

        log_safe(
            user_id=None,
            action="issue.external_relinked",
            resource=issue_id,
            params={"from_key": from_key, "external_key": answered_key},
        )
        from app.services.admin_queue_notify import request_refresh

        request_refresh()
        return True
    if result.permanent_error:
        triage.mark_relink_error(issue_id, from_key, error=result.permanent_error)
        return False
    if result.attempted:
        attempts = triage.record_failed_relink_send(
            issue_id, from_key, base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS
        )
        logger.info("support relink for %s failed transiently (attempt %d); backing off", issue_id, attempts)
        _retry_soon(attempts, result)
    return False


def deliver_relink(issue_id: str, pending: dict[str, Any] | None = None) -> bool:
    return _guarded("relink", issue_id, lambda: _deliver_relink(issue_id, pending))


#: The most ids ``comment.attachment_ids`` may carry; more is ``invalid_payload``.
_MAX_COMMENT_ATTACHMENTS = 5


def _upload_bytes(upload: dict[str, Any]) -> bytes | SendResult:
    """One uploaded file's bytes, or the outcome that stands in for them.

    The path is ``app/api/issues.py``'s, like the screenshot's, so the layout
    is written once. The id is re-validated against ``ATTACHMENT_ID_RE``
    HERE, where it is appended to a directory, rather than trusted because
    the route that minted it validated it — the implicit coupling
    ``security.md`` §6 says not to rely on, and the same re-check the serve
    route makes.

    **Missing bytes are permanent**: Agnes is the only place they ever were,
    so no retry brings them back. Any other read failure is transient.
    """
    from app.api.issues import upload_dir

    upload_id = str(upload.get("id") or "")
    if not ATTACHMENT_ID_RE.match(upload_id):
        logger.error("upload %r has an id this instance will not read a path from; stamping it", upload_id)
        return SendResult(permanent_error="unusable upload id", attempted=False)
    try:
        path = upload_dir(str(upload["issue_id"])) / upload_id
        data = path.read_bytes()
    except FileNotFoundError:
        logger.error("upload %s: its bytes are gone from this instance; stamping it", upload_id)
        return SendResult(permanent_error="the file is no longer stored on this instance", attempted=False)
    except Exception:  # a read failure is this instance's, and may clear
        logger.warning("upload %s could not be read; will retry", upload_id, exc_info=True)
        return SendResult()
    if len(data) > WIRE_UPLOAD_MAX_BYTES:
        return SendResult(
            permanent_error=f"{len(data)} bytes is over the {WIRE_UPLOAD_MAX_BYTES} byte limit", attempted=False
        )
    return data


def post_comment_attachment(upload: dict[str, Any]) -> SendResult:
    """Put one uploaded file on the ticket. Returns the tracker's id for it.

    Phase 1 of a comment's delivery, one call per file: the request cap is per
    call and base64 inflates by four thirds, so a comment's files cannot share
    one. Posts NO comment on the far side — measured — which is why the
    comment must follow, naming the id this returns.

    ``attachment.id`` is THIS instance's id for the file, and it is what the
    receiver keys idempotency on: a crash between its answer and the id being
    recorded re-sends and gets the same tracker id back as a replay, not a
    second copy on the ticket.
    """
    data = _upload_bytes(upload)
    if isinstance(data, SendResult):
        return data
    from app.api.issues import normalize_upload_filename

    # The route's own rule, not a second one: a no-op on a name the route
    # already normalized, and the repair for a row written before it did.
    filename = normalize_upload_filename(upload.get("filename"))
    payload = {
        "contract_version": CONTRACT_VERSION,
        "op": "comment_attachment",
        "issue_id": upload["issue_id"],
        # Carried for the receiver's log line; it resolves the ticket from the
        # issue id, as every other operation does.
        "comment_id": upload["comment_id"],
        "attachment": {
            "id": upload["id"],
            "filename": filename,
            # The stored type, already reduced to a bare storable token by the
            # upload route. The receiver passes it through and Jira sniffs only
            # the generic one; a wrong specific type costs a link where a
            # picture was meant, which is not worth a refusal.
            "content_type": upload.get("media_type") or None,
            "data_base64": base64.b64encode(data).decode("ascii"),
        },
    }
    result = _delivered_id(
        _post(payload, op="comment_attachment"), "external_attachment_id", op="comment_attachment", ref=upload["id"]
    )
    # What the receiver accepts in `comment.attachment_ids`, refused otherwise
    # as `invalid_payload`, permanently: checked here, where a bad id costs a
    # retry of one file, rather than on the comment, where it would strand it.
    if result.ok and not TRACKER_ATTACHMENT_ID_RE.match(str(result.external_id)):
        # Permanent, not retried: the receiver keys this operation's
        # idempotency on THIS instance's upload id, so every retry is answered
        # with a replay of the same unusable id. Retrying only re-sends the
        # whole file to be told the same thing.
        logger.warning(
            "support comment_attachment for %s returned an id the comment operation would refuse; stamping it",
            upload["id"],
        )
        return SendResult(permanent_error="the tracker returned an attachment id the comment cannot name")
    return result


# ---------------------------------------------------------------------------
# Delivery: read, send, record. The layer both triggers share.
# ---------------------------------------------------------------------------


def _backoff_seconds(attempts: int) -> int:
    return min(_BACKOFF_MAX_SECONDS, _BACKOFF_BASE_SECONDS * 2 ** min(attempts - 1, 12))


@contextmanager
def collecting_retries() -> Iterator[list[datetime]]:
    wanted: list[datetime] = []
    token = _retries_wanted.set(wanted)
    try:
        yield wanted
    finally:
        _retries_wanted.reset(token)


def enqueue_retry(run_after: datetime) -> None:
    try:
        from src.repositories import jobs_repo

        jobs_repo().enqueue("support-sync", {"retry": True}, run_after=run_after, idempotency_key=RETRY_SOON_KEY)
    except Exception:
        logger.warning("could not schedule an early support-sync; the next tick retries", exc_info=True)


def _retry_soon(attempts: int, result: SendResult, *, not_before: datetime | None = None) -> None:
    if attempts <= 0:
        return
    try:
        now = datetime.now(UTC)
        delay = max(float(_backoff_seconds(attempts)), result.retry_after_seconds or 0.0)
        if not_before is not None:
            delay = max(delay, (not_before - now).total_seconds())
        if delay >= support_config.retry_interval_seconds():
            return
        run_after = now + timedelta(seconds=delay)
    except Exception:
        logger.warning("could not work out when to retry early; the next tick retries", exc_info=True)
        return
    wanted = _retries_wanted.get()
    if wanted is None:
        enqueue_retry(run_after)
    else:
        wanted.append(run_after)


def _repo() -> Any:
    from src.repositories import issue_reports_repo

    return issue_reports_repo()


def _guarded(what: str, ref: str, fn: Any) -> bool:
    """Run one delivery, absorbing an unexpected failure.

    Both callers drain batches — the write path a background task, the worker
    a loop — so an exception from ONE row must not take the rest of the tick
    with it. Deliberately not a bare pass: the traceback is logged, and the
    row keeps its markers, so it is retried next tick rather than silently
    dropped.
    """
    try:
        return bool(fn())
    except Exception:
        logger.exception("support %s failed unexpectedly for %s; leaving it queued", what, ref)
        return False


def _warn_not_linked(issue_id: str, external_id: str, current: dict[str, Any]) -> None:
    linked = current.get("external_key")
    if linked:
        advice = f"it is linked to {linked} and Agnes ignores {external_id}; close whichever one is not in use"
    elif current.get("status") == "resolved":
        advice = f"it was resolved locally while it was being filed and Agnes will not apply its updates; close {external_id}"
    else:
        advice = f"the report changed while it was being filed; check whether {external_id} is needed"
    logger.warning("issue %s was not linked to %s, which the tracker created: %s", issue_id, external_id, advice)


def _triage_lines(row: dict[str, Any]) -> dict[str, str]:
    try:
        return triage_context(row)
    except Exception:
        logger.warning("issue %s: could not work out the triage lines; filing without them", row["id"], exc_info=True)
        return {}


def _withdraw_unlinked(issue_id: str, key: str, current: dict[str, Any]) -> bool:
    if current.get("external_key"):
        return False
    if current.get("status") == "resolved" and _repo().duplicate_of(issue_id) is None:
        return False
    from src.repositories import issue_triage_repo

    if not issue_triage_repo().withdraw_unlinked_ticket(issue_id, key):
        return False
    logger.info("issue %s left the support tracker while %s was being filed; withdrawing that ticket", issue_id, key)
    deliver_withdraw(issue_id)
    return True


def _leave_tracker(row: dict[str, Any]) -> bool:
    from src.issue_triage import REASON_TRACKER_REFUSED, decline_responder
    from src.repositories import RequiresPostgresBackend, issue_triage_repo

    try:
        responder = decline_responder()
        if responder is None:
            return False
        version = issue_triage_repo().leave_tracker(str(row["id"]), responder=responder, reason=REASON_TRACKER_REFUSED)
    except RequiresPostgresBackend:
        return False
    if version is None:
        return False
    from app.services.issue_responders import announce_assignment

    announce_assignment(row, responder, version)
    return True


def _deliver_report(issue_id: str) -> bool:
    """File one report if it still needs filing. Safe to call twice.

    Every precondition is re-checked HERE rather than trusted from the
    caller, because the two callers see different-aged facts: the write
    path's background task runs after its response and may be beaten to the
    row by a worker tick, and the worker's own queue read is a moment old by
    the time it gets here.

    The ``cutover_at`` check is repeated here even though
    ``list_pending_reports`` already applies it. The write path does not go
    through that query at all, so this is the only thing standing between a
    misconfigured instance and mailing every historical reporter — and it is
    cheap.
    """
    repo = _repo()
    row = repo.get(issue_id)
    if row is None:
        return False
    if row.get("external_key"):
        return True  # already filed; nothing to do and nothing to re-send
    if row.get("external_error"):
        return False  # out of the queue until a human clears it
    if held_from_tracker(row):
        return False
    if withheld_from_tracker(row):
        if not _leave_tracker(row):
            repo.mark_external_error(issue_id, error=RESTRICTED_WITHHELD)
        return False
    if row.get("status") == "resolved":
        # Same exclusion `list_pending_reports` applies, repeated here
        # because this function is the one both triggers share. Filing a
        # report already closed locally raises a ticket for it, MAILS the
        # reporter about it, and hands the tracker ownership of its status —
        # so the next inbound snapshot reopens what Agnes shows resolved.
        # Reachable on the write path today: the screenshot wait holds this
        # task for up to 20 s, which is room enough for an admin to resolve.
        return False
    cutover = support_config.cutover_at()
    # Past every row-state precondition, and not a row a CONFIGURED cutover
    # excludes for ever: this report would go if the configuration let it.
    # Only then is the unconfigured mirror what stands in its way, and only
    # then does naming the missing variables point at a repair that would
    # move THIS report.
    #
    # `cutover_excludes` rather than the inline test the line below uses, and
    # they deliberately answer differently on `cutover is None`: that one
    # decides whether to SEND, this one decides whether to explain why
    # nothing is being sent. Shared with `/admin/issues` because writing the
    # rule twice is how the two surfaces came to disagree in the first place.
    if not support_config.cutover_excludes(row["created_at"], cutover):
        support_config.warn_outbound_unconfigured()
    # `created_at` is NOT NULL, so this reads the column directly rather than
    # guarding it. The guard it replaces defaulted a missing value to SEND,
    # which is the one outcome the cutover exists to prevent.
    if cutover is None or row["created_at"] < cutover:
        return False
    if _screenshot_still_coming(row):
        # Re-checked HERE, not only in the queue, for the same reason every
        # other precondition is: this is the function BOTH triggers call, and
        # the write path never goes through `list_pending_reports` at all. A
        # tick that read the row a moment ago is also working from older facts
        # than this.
        logger.info(
            "issue %s: waiting for the screenshot its client announced; not filing yet",
            row["id"],
        )
        return False

    before_routing = _before_routing(repo, issue_id)
    result = post_file(row, before_routing) if before_routing else post_file(row)
    if result.ok and result.external_id:
        # The status was checked above, but `post_file` can run for 30
        # seconds and `resolve()` is free to win during it — so the link is
        # recorded CONDITIONALLY and the answer is read. Without that the
        # tracker took ownership of a report an admin had just closed, and
        # its next snapshot reopened it.
        if not repo.mark_external_filed(
            issue_id, external_key=result.external_id, in_description=result.before_routing_ids
        ):
            current = repo.get(issue_id) or {}
            if current.get("external_key") == result.external_id:
                return True
            if _withdraw_unlinked(issue_id, result.external_id, current):
                return False
            _warn_not_linked(issue_id, result.external_id, current)
            return bool(current.get("external_key"))
        from src.audit_helpers import log_safe

        log_safe(
            user_id=None,
            action="issue.external_filed",
            resource=issue_id,
            params={"external_key": result.external_id},
        )
        from app.services.admin_queue_notify import request_refresh
        from app.services.issue_reply_notify import NO_LONGER_WAITING, clear_awaiting

        request_refresh()
        clear_awaiting(issue_id, NO_LONGER_WAITING)
        return True
    if result.permanent_error:
        # Guarded, and the answer is read: a concurrent sender may already
        # have been handed a key. A row carrying BOTH is filed (so the local
        # Resolve is refused) AND errored (so its thread leaves the comment
        # queue), which strands every later reply from that reporter.
        if not repo.mark_external_error(issue_id, error=result.permanent_error):
            logger.warning(
                "support refused issue %s permanently (%s), but it had already been filed — "
                "keeping the filing and discarding the refusal.",
                issue_id,
                result.permanent_error,
            )
        return False
    # Transient. **Record the attempt and stand down for a while.** Writing
    # nothing was the original design — the absence of a marker is the queue —
    # but it also meant a report nobody can deliver kept its place at the head
    # of an ordered, LIMITed window for ever, and newer reports behind it were
    # never attempted at all. The row still has no delivery marker and is
    # still queued; it just stops being first.
    if not result.attempted:
        # Nothing was sent, so nothing failed. Backing off here would make an
        # unconfigured instance schedule delay onto reports it will never
        # send, and a mistyped URL push the whole backlog hours out while the
        # operator is fixing it.
        return False
    attempts = repo.record_failed_send(
        issue_id,
        base_seconds=_BACKOFF_BASE_SECONDS,
        max_seconds=_BACKOFF_MAX_SECONDS,
    )
    logger.info("support file for %s failed transiently (attempt %d); backing off", issue_id, attempts)
    _retry_soon(attempts, result, not_before=row["created_at"] + timedelta(seconds=_IMMEDIATE_SEND_GRACE_SECONDS))
    return False


def _within_send_grace(created: Any) -> bool:
    """Is this row still inside the window where an upload may yet arrive?

    The shared half of the two deferrals below. Both ask the same three
    questions — was something announced, has it landed, is the deadline
    past — and only the middle one differs between them; this is the third,
    written once so a clock-skew or naive-datetime fix cannot reach one and
    miss the other.

    An unreadable timestamp answers ``False``: do not hold a row hostage to
    a column nobody can parse.
    """
    if not isinstance(created, datetime):
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return (datetime.now(UTC) - created).total_seconds() < _SCREENSHOT_GIVE_UP_SECONDS


def _screenshot_still_coming(row: dict[str, Any]) -> bool:
    """Whether this report is waiting for an attachment that may yet arrive.

    True only while all three hold: the client SAID one is coming, none has
    landed, and the deadline has not passed. Filing in that window costs the
    report its screenshot permanently — the attachment rides the file
    operation, and recording ``external_key`` takes the row out of the queue
    for good — so this defers instead.

    **Bounded, because the alternative failure is worse.** A capture that
    crashes, or a client that closes the tab, would otherwise leave the report
    deferred for ever and support would never see it at all. Past the deadline
    it files without the attachment.
    """
    if not row.get("screenshot_expected") or row.get("screenshot_path"):
        return False
    return _within_send_grace(row.get("created_at"))


def _uploads_still_coming(comment: dict[str, Any], repo: Any) -> bool:
    """Whether this comment is waiting for files that may yet arrive.

    :func:`_screenshot_still_coming` solved this once for the filing
    screenshot; this is the same three conditions asked of a comment, sharing
    the deadline half through :func:`_within_send_grace`:

    * the client SAID files are coming (``attachments_expected``),
    * fewer than that many have landed,
    * and the deadline has not passed.

    **Bounded, because the alternative failure is worse** — a tab closed
    mid-upload would otherwise hold the reporter's words back for ever, and
    words without a picture still reach support. Past the deadline it sends
    with whatever landed.

    The count is a query rather than a column on the comment, so nothing has
    to keep a counter honest across a failed upload, a retry, and a row the
    client never got an answer about. It runs only when a count was announced,
    which is the web reply box and nothing else — every other caller pays one
    dictionary lookup and returns.
    """
    expected = int(comment.get("attachments_expected") or 0)
    if expected <= 0:
        return False
    try:
        landed = int(repo.count_uploads(str(comment["id"])))
        latest = repo.latest_upload_at(str(comment["id"])) if 0 < landed < expected else None
    except Exception:
        # Sending costs a comment with words at most a picture. One with none
        # would be stamped as having nothing to send, over a blip, so it waits.
        words = _has_words(comment)
        logger.exception(
            "could not count uploads for comment %s; %s",
            comment.get("id"),
            "sending rather than deferring" if words else "deferring: it has no text to send without them",
        )
        return not words
    return landed < expected and _within_send_grace(latest or comment.get("created_at"))


#: How many transient failures one file may cost before it stops holding its
#: comment back.
#:
#: The comment waits for its files because the order cannot be repaired (see
#: the "Files first" note in :func:`_deliver_comment`); a file that never
#: crosses must not cost the reporter their words, so the wait is bounded.
#: Five failures on the backoff below is at least half an
#: hour of trying, and in practice over an hour, since the worker offers the
#: comment only once per retry interval.
#:
#: **Reaching it does not abandon the file.** It is tried once more, schedule
#: notwithstanding, right before the comment goes, and stamped only once the
#: comment HAS gone (``mark_uploads_left_out``). During an outage the comment
#: fails as well and nothing is stamped, so an outage alone never costs a
#: picture; what costs one is a tracker that takes the words and keeps
#: refusing the file.
#:
#: **A comment with no words is bounded by it too**, although there are no
#: words to protect: an unbounded hold would keep it the thread's oldest
#: unsent comment for ever, and every later reply behind it. Past the bound
#: it is stamped rather than sent (:func:`_refuse_wordless_comment`), and that
#: is the one case where an outage alone can cost a file.
_UPLOAD_HOLD_ATTEMPTS = 5


def _has_words(comment: dict[str, Any]) -> bool:
    """Whether a comment says anything, as opposed to carrying only files.

    ``add_comment`` stores blank text as ``""`` and accepts it only when files
    were announced, so this is the one question that separates a reply that
    is only a PDF from every other comment.
    """
    return bool(str(comment.get("body") or "").strip())


def _send_upload(upload: dict[str, Any], repo: Any) -> tuple[SendResult, int]:
    """Send one file and record what the answer meant.

    Returns the answer and the file's attempt count afterwards, which is what
    tells the comment's delivery whether a transient failure still holds it
    back. The shared step of both triggers, as :func:`_deliver_comment` is for
    comments: the comment's own delivery calls it for the files it is owed,
    and the queue drain for whatever is due.

    **Under the file's own claim, against a fresh read.** ``upload`` is a
    queue read, and between it and here the uploader may have deleted the
    file or a concurrent drain may have sent it. The delete refuses while the
    claim is held, so once it is held the re-read is the truth: a removed
    file answers ``withdrawn`` and is never posted, and one that
    already crossed answers its tracker id without a second copy on the wire.
    Not won means another process holds the file right now, which is
    "nothing was sent" to every caller.
    """
    attempts = int(upload.get("attempts") or 0)
    with repo.claim_upload_send(str(upload["id"])) as claimed:
        if not claimed:
            return SendResult(attempted=False), attempts
        fresh = repo.get_upload(str(upload["issue_id"]), str(upload["id"]))
        if fresh is None or fresh.get("removed_at"):
            return SendResult(attempted=False, withdrawn=True), attempts
        if fresh.get("external_attachment_id"):
            return SendResult(external_id=str(fresh["external_attachment_id"])), attempts
        if fresh.get("external_error"):
            return SendResult(permanent_error=str(fresh["external_error"]), attempted=False), attempts
        return _post_upload(upload, repo, attempts)


def _post_upload(upload: dict[str, Any], repo: Any, attempts: int) -> tuple[SendResult, int]:
    """:func:`_send_upload` past its claim: the request, and what it meant.

    The attempt is recorded BEFORE the request (``mark_upload_send_attempted``),
    since after it there may be nothing left to record it: an answer lost to
    a timeout, or a process that dies. From then on the uploader's delete is
    refused. Conservative on the few paths inside the call that send nothing
    (bytes that cannot be read, a URL refused as cleartext): those files are
    lost or misconfigured anyway.
    """
    repo.mark_upload_send_attempted(str(upload["id"]))
    result = post_comment_attachment(upload)
    if result.ok and result.external_id:
        if not repo.mark_upload_external(
            str(upload["id"]), external_attachment_id=result.external_id, issue_key=upload.get("issue_key")
        ):
            # The report moved to another ticket while this was in flight;
            # the id is the old ticket's. Left queued for the new one, and not
            # counted as a failure of the file.
            logger.warning(
                "support upload %s crossed to a ticket the report no longer points at; left queued", upload["id"]
            )
            return SendResult(attempted=False), attempts
    elif result.permanent_error:
        # A refusal the TRACKER returned is guarded on its ticket, like the
        # id above; one from this instance (`attempted=False`: no request was
        # made, e.g. the bytes are gone) stands whatever ticket is current.
        if not repo.mark_upload_external_error(
            str(upload["id"]),
            error=result.permanent_error,
            issue_key=upload.get("issue_key") if result.attempted else None,
        ):
            # Refused by a ticket the report no longer points at: no verdict
            # on this file, and the comment must not post under that ticket.
            logger.warning(
                "support upload %s was refused by a ticket the report no longer points at; left queued", upload["id"]
            )
            return SendResult(attempted=False), attempts
    elif result.attempted:
        # Nothing-was-sent (`attempted=False`) is not counted, for the reason
        # `_deliver_report` gives: backing off on a configuration gap pushes
        # a whole backlog into the future while the operator fixes a typo.
        attempts = repo.record_failed_upload_send(
            str(upload["id"]), base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS
        )
        logger.info("support upload %s failed transiently (attempt %d); backing off", upload["id"], attempts)
        _retry_soon(attempts, result)
    return result, attempts


def _near_deadline(deadline: float | None) -> bool:
    """Whether another whole send would overrun a tick's budget — the margin
    ``fetch_pending_attachments`` explains, applied to the sends here."""
    return deadline is not None and time.monotonic() >= deadline - _TIMEOUT_SECONDS


@dataclass(frozen=True)
class _CommentFiles:
    named: list[str]
    linked: list[dict[str, Any]]


def _is_link_sized(upload: dict[str, Any]) -> bool:
    return int(upload.get("size_bytes") or 0) > WIRE_UPLOAD_MAX_BYTES


def _send_comment_files(
    comment: dict[str, Any], repo: Any, *, deadline: float | None, issue_key: str | None = None
) -> _CommentFiles | None:
    """Phase 1: make sure the tracker holds every file this comment is owed.


    **What happens when ONE file fails for good: the comment goes anyway,
    with the files that worked.** A reporter's words are the thing support
    needs; a picture is evidence for them. Holding the words hostage to one
    refused file means support never hears from this person at all, over an
    outcome no retry can change — and "a thread that is missing a picture"
    is a smaller and more honest failure than "a thread that is missing a
    reply". The cost is real and accepted: the text may say "see the
    screenshot" about a file that is not there. What keeps that from being
    silent is the stamp on the file (``external_error``), which is the record
    that the thread and this instance disagree. Telling support on the ticket
    itself would need a receiver field for it; nothing in the contract today
    carries one, and rewriting the reporter's body to say so is ruled out.

    A TRANSIENT failure is the opposite call, because waiting can fix it: the
    comment defers while the file backs off, up to ``_UPLOAD_HOLD_ATTEMPTS``.

    Sends stop at the first transient failure that still holds: the comment
    is not going this pass, so every further file would only be spending a
    timeout against a tracker that has just failed. The queue drain sends
    those on their own schedule.
    """
    sent: list[str] = []
    linked: list[dict[str, Any]] = []
    attempted_any = False
    holding = False
    for upload in repo.list_comment_uploads(str(comment["id"])):
        if upload.get("external_attachment_id"):
            sent.append(str(upload["external_attachment_id"]))
            continue
        if upload.get("external_error"):
            continue  # refused for good; the comment goes without it
        if _is_link_sized(upload):
            linked.append(upload)
            continue
        attempts = int(upload.get("attempts") or 0)
        exhausted = attempts >= _UPLOAD_HOLD_ATTEMPTS
        if not upload.get("due") and not exhausted:
            holding = True  # backing off, and still entitled to hold
            continue
        if attempted_any and _near_deadline(deadline):
            return None
        attempted_any = True
        result, attempts = _send_upload({**upload, "issue_key": issue_key}, repo)
        if result.withdrawn:
            continue  # deleted since this list was read; the comment goes without it
        if result.ok and result.external_id:
            sent.append(str(result.external_id))
        elif result.permanent_error:
            logger.warning(
                "comment %s: file %s was refused permanently (%s); the comment will go without it",
                comment["id"],
                upload["id"],
                result.permanent_error,
            )
        elif not result.attempted:
            return None  # nothing left this instance; not the file's fault
        elif attempts < _UPLOAD_HOLD_ATTEMPTS:
            return None
    if holding:
        return None
    # The comment's own send is one more call against the same budget.
    if attempted_any and _near_deadline(deadline):
        return None
    # Every id here passed `TRACKER_ATTACHMENT_ID_RE` before it was stored.
    # The slice is the receiver's own cap; the upload route enforces the same
    # number under a row lock, so it is not expected to bite — but if it ever
    # does, naming five of six files beats a comment refused as
    # `invalid_payload`, which is permanent.
    return _CommentFiles(named=sent[:_MAX_COMMENT_ATTACHMENTS], linked=linked)


def _hold_and_mint_links(linked: list[dict[str, Any]], repo: Any, held: ExitStack) -> list[tuple[str, str]] | None:
    from app.services.issue_file_links import link_line, mint

    minted: list[tuple[str, str]] = []
    for upload in linked:
        if not held.enter_context(repo.claim_upload_send(str(upload["id"]))):
            return None
        fresh = repo.get_upload(str(upload["issue_id"]), str(upload["id"]))
        if fresh is None or fresh.get("removed_at"):
            continue
        link = mint(str(upload["issue_id"]), str(upload["id"]))
        if link is None:
            logger.warning(
                "upload %s is too large to attach and this instance has no https public URL to link it from",
                upload["id"],
            )
            continue
        minted.append((str(upload["id"]), link_line(str(upload.get("filename") or ""), upload["size_bytes"], link)))
    return minted


def _record_comment_files(comment: dict[str, Any], repo: Any, named: list[str], result: SendResult) -> None:
    """After the comment is recorded as sent: say which files are not in it.

    Two ways a file ends up outside the thread, and both are recorded on the
    file rather than only logged, because the comment has just left the
    queue and nothing will ever look at it again:

    * **Dropped by the receiver** (``dropped_attachment_ids``). The tracker
      holds the file but did not draw it. The two sides disagree, and this
      is the only record of it.
    * **Not named**: the comment went without it — the hold gave up, the cap
      cut it, or the queue drain put it on the tracker while the comment was
      already on its way. Stamped now, and not earlier, so an outage that
      failed the comment as well abandoned nothing.

    **Never raises.** The comment is already recorded as sent; a failure here
    must not turn a delivered comment into a failed one and stall its thread.
    It costs the stamps, which is said loudly rather than swallowed.
    """
    try:
        _stamp_left_out_files(comment, repo, named, result)
    except Exception:
        logger.exception(
            "comment %s was sent, but recording which of its files are not in it failed; those rows are unstamped",
            comment.get("id"),
        )


def _stamp_left_out_files(comment: dict[str, Any], repo: Any, named: list[str], result: SendResult) -> None:
    comment_id = str(comment["id"])
    dropped = [d for d in result.dropped_attachment_ids if d in named]
    if result.dropped_attachment_ids:
        logger.warning(
            "comment %s: the tracker did not draw file(s) %s into it; recorded on the file rows",
            comment_id,
            ", ".join(result.dropped_attachment_ids),
        )
    if dropped:
        repo.record_dropped_uploads(
            comment_id,
            dropped,
            error="the tracker holds this file but dropped it from the comment (dropped_attachment_ids)",
        )
    left_out = repo.mark_uploads_left_out(
        comment_id, named=named, error="not in the thread: the comment was sent without it"
    )
    if left_out:
        logger.warning("comment %s went without %d of its file(s)", comment_id, left_out)


def _deliver_comment(comment: dict[str, Any], *, deadline: float | None = None) -> bool:
    """Send one reporter comment if it still needs sending.

    Takes the row rather than an id: both callers already hold one (the write
    path from ``add_comment``, the worker from its queue read), and a
    dedicated single-comment read would exist only to serve this.

    **Refuses to send before its issue is filed.** The tracker resolves the
    ticket from the Agnes issue id, so a comment that arrives first has
    nowhere to land and comes back 404 — which this module classifies as
    permanent, stranding a comment whose only problem was arriving early.
    """
    if comment.get("external_comment_id"):
        return True  # already sent
    if comment.get("external_error"):
        return False  # stranded until a human clears it
    if comment.get("author_kind") not in OUTBOUND_AUTHOR_KINDS:
        # **A tripwire, unreachable by construction.** The only kind this
        # excludes is `support`, a comment that ARRIVED from the tracker, and
        # three things already stop one reaching here: it carries an
        # `external_comment_id` (the branch above), the queue's `WHERE` does
        # not select it, and the write path hands this function a row whose
        # kind it derived locally as `reporter` or `admin`. Kept because
        # sending one would put the tracker's own words back on its own
        # ticket, and a guard on the function that does the sending is the
        # one place that cannot be bypassed by a new caller.
        return False
    repo = _repo()
    # **One delivery of a comment at a time, across every process.** The
    # upload trigger and a worker tick can both get here; the receiver keeps
    # the first payload it is sent for this comment and replays it to the
    # second, so two deliveries reading different file sets would each record
    # their own set against a thread that holds one. The loser defers, and the
    # winner re-reads the markers the previous holder may have just written.
    with repo.claim_comment_delivery(str(comment["id"])) as claimed:
        if not claimed:
            logger.info("comment %s is being delivered elsewhere; leaving it to that delivery", comment["id"])
            return False
        fresh = repo.get_comment(str(comment["id"]))
        if fresh is None:
            return False
        comment = {
            **comment,
            "external_comment_id": fresh.get("external_comment_id"),
            "external_error": fresh.get("external_error"),
        }
        if comment["external_comment_id"]:
            return True
        if comment["external_error"]:
            return False
        return _deliver_claimed_comment(comment, repo, deadline=deadline)


def _deliver_claimed_comment(comment: dict[str, Any], repo: Any, *, deadline: float | None) -> bool:
    """:func:`_deliver_comment` past its claim: the send itself."""
    issue = repo.get(str(comment["issue_id"]))
    if issue is None or not issue.get("external_key"):
        return False
    if key_released(str(issue["id"]), str(issue["external_key"])):
        return False

    if _uploads_still_coming(comment, repo):
        # Same shape, same reason and the same deadline as
        # `_screenshot_still_coming` on the report path: the files ride
        # requests the client cannot start until it holds this comment's 201,
        # and `external_comment_id` takes the row out of the queue for good.
        # Sending now means the comment reaches the ticket naming pictures
        # that are not there and never can be.
        logger.info(
            "comment %s: waiting for the %d file(s) its client announced; not sending yet",
            comment["id"],
            int(comment.get("attachments_expected") or 0),
        )
        return False

    # **Never overtake an older unsent comment on the same issue.**
    # The queue orders a thread by time precisely because nothing reorders a
    # tracker thread after the fact — but the write path schedules each
    # comment as its own background task, so two follow-ups posted seconds
    # apart race, and whichever POST wins is the order support reads.
    # Deferring puts them back in order: the worker drains a thread
    # oldest-first in one pass.
    oldest = repo.oldest_pending_comment_id(str(comment["issue_id"]))
    if oldest is not None and str(oldest) != str(comment["id"]):
        logger.info(
            "comment %s waits for an older unsent comment on the same issue; leaving it to the retry worker",
            comment["id"],
        )
        return False

    # **Files first.** The receiver draws a file into a comment at the moment
    # the comment is written and never re-reads it, so a comment sent before
    # its files names nothing, and a file sent after it is invisible. Past
    # the ordering guard above on purpose: only the thread's oldest unsent
    # comment spends a single byte on the wire.
    issue_key = str(issue["external_key"])
    if issue.get("external_replies_closed"):
        rebound = _rebind(comment, issue, repo)
        if rebound is None:
            return False
        issue_key = rebound
    files = _send_comment_files(comment, repo, deadline=deadline, issue_key=issue_key)
    if files is None:
        logger.info("comment %s: its files are not all on the tracker yet; not sending", comment["id"])
        return False
    with ExitStack() as held:
        links = _hold_and_mint_links(files.linked, repo, held)
        if links is None:
            logger.info("comment %s: one of its linked files is held elsewhere; not sending", comment["id"])
            return False
        return _post_comment_with_files(comment, repo, issue_key=issue_key, named=files.named, links=links)


def _rebind(comment: dict[str, Any], issue: dict[str, Any], repo: Any) -> str | None:
    issue_id, comment_id, from_key = str(issue["id"]), str(comment["id"]), str(issue["external_key"])
    result = post_rebind(issue_id, from_key, issue["number"])
    if result.ok and result.external_id:
        if repo.rebind_external_key(issue_id, from_key=from_key, to_key=result.external_id):
            if result.external_id != from_key:
                from src.audit_helpers import log_safe

                log_safe(
                    user_id=None,
                    action="issue.external_rebound",
                    resource=issue_id,
                    params={"from_key": from_key, "external_key": result.external_id},
                )
            return result.external_id
        current = repo.get(issue_id) or {}
        if not current.get("external_key") or current.get("external_replies_closed"):
            return None
        return str(current["external_key"])
    if result.permanent_error:
        if repo.mark_comment_external_error(
            comment_id,
            error=f"not sent: moving the report to a new ticket failed ({result.permanent_error})",
            issue_key=from_key,
        ):
            _stamp_refused_comment_files(repo, comment_id)
        return None
    if result.attempted:
        attempts = repo.record_failed_comment_send(
            comment_id, base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS
        )
        logger.info("support rebind for %s failed transiently (attempt %d); the thread backs off", issue_id, attempts)
        _retry_soon(attempts, result)
    return None


def _post_comment_with_files(
    comment: dict[str, Any], repo: Any, *, issue_key: str, named: list[str], links: list[tuple[str, str]]
) -> bool:
    if not named and not links and not _has_words(comment):
        _refuse_wordless_comment(repo, str(comment["id"]), issue_key=issue_key)
        return False

    result = post_comment(comment, attachment_ids=named, link_lines=[line for _, line in links])
    if not result.ok and not result.permanent_error and result.attempted:
        # Transient. Back the THREAD off, for the same reason a report backs
        # off: the comment window is ordered with a LIMIT, so threads whose
        # oldest reply keeps failing would fill every tick and a newer
        # thread's reply would never be attempted. The per-issue cap does not
        # cover this — it bounds one issue's share, not how many issues.
        #
        # Ordering is untouched: this decides WHEN the thread is offered, and
        # `oldest_pending_comment_id` still refuses to let anything overtake
        # this comment meanwhile.
        attempts = repo.record_failed_comment_send(
            str(comment["id"]),
            base_seconds=_BACKOFF_BASE_SECONDS,
            max_seconds=_BACKOFF_MAX_SECONDS,
        )
        logger.info(
            "support comment %s failed transiently (attempt %d); the thread backs off",
            comment["id"],
            attempts,
        )
        _retry_soon(attempts, result)
        return False
    if result.ok and result.external_id:
        # **No audit row here, unlike the report path, and that asymmetry is
        # deliberate.** `issue.external_filed` records an AUTHORITY change —
        # the tracker now owns that report's status and the local Resolve is
        # refused from then on. Sending a comment transfers nothing and
        # refuses nothing; it copies text the reporter wrote and can already
        # read. The durable record that it went is the column written on the
        # next line, not an event. Logging one per comment would add the
        # feature's highest-volume write to the audit trail while recording
        # no decision anybody made.
        if links:
            repo.mark_uploads_linked(str(comment["id"]), [upload_id for upload_id, _ in links])
        if not repo.mark_comment_external(
            str(comment["id"]), external_comment_id=result.external_id, issue_key=issue_key
        ):
            # Unlinked while in flight, and the tracker ACCEPTED it: the reply
            # is on a ticket the report no longer points at. Its id is not
            # recorded (that link is gone), and it is not re-queued either —
            # the next filing would post the same words to a second ticket.
            # A terminal stamp naming where it went leaves that choice to a
            # person, and its files go out of the queue with it.
            stamp = f"reached {issue_key} after the report was unlinked from it; not re-sent"
            logger.warning("comment %s %s", comment["id"], stamp)
            repo.mark_comment_external_error(str(comment["id"]), error=stamp)
            _stamp_refused_comment_files(
                repo, str(comment["id"]), error="not in the thread: its comment reached a ticket since unlinked"
            )
            return False
        _record_comment_files(comment, repo, named, result)
        return True
    if result.permanent_error:
        if not repo.mark_comment_external_error(str(comment["id"]), error=result.permanent_error, issue_key=issue_key):
            return False
        # Its files leave the queue with it (the queue excludes a refused
        # comment), so they are stamped rather than left unsent and unmarked
        # — the ones that crossed as well: they are in the ticket's panel but
        # in no comment. `named=[]` because the refused comment named nothing.
        # Unlinking the report releases both stamps together.
        _stamp_refused_comment_files(repo, str(comment["id"]))
    return False


#: What a comment with no words and no file that crossed is stamped with.
_WORDLESS_COMMENT_ERROR = "not sent: it has no text, and none of its files reached the tracker"

#: And each of its files, including one uploaded onto it afterwards.
_WORDLESS_COMMENT_FILE_ERROR = "not in the thread: its comment had no text and was never sent"


def _refuse_wordless_comment(repo: Any, comment_id: str, *, issue_key: str) -> None:
    """Take a comment with no words and no file left out of the queue.

    Its files were refused, withdrawn, never arrived inside the window, or
    ran out their hold, so there is nothing to send: the receiver refuses a
    blank body naming no file, permanently, and would be right to. Stamped
    here rather than sent to be refused, and rather than left queued, where it
    would hold every later reply on the thread behind it
    (``oldest_pending_comment_id``).

    The same clearable stamp a refusal leaves, and **guarded on the ticket the
    same way**: an unlink while this held the claim has already released the
    stamps, and an unguarded write would strand the comment for the next
    filing.
    """
    if not repo.mark_comment_external_error(comment_id, error=_WORDLESS_COMMENT_ERROR, issue_key=issue_key):
        return
    logger.warning("comment %s has no text and no file that reached the tracker; not sending it", comment_id)
    _stamp_refused_comment_files(repo, comment_id, error=_WORDLESS_COMMENT_FILE_ERROR)


#: What a file on a comment the tracker refused for good is stamped with.
_REFUSED_COMMENT_FILE_ERROR = "not in the thread: the tracker refused the comment it belongs to"


def _stamp_refused_comment_files(repo: Any, comment_id: str, *, error: str = _REFUSED_COMMENT_FILE_ERROR) -> None:
    try:
        repo.mark_uploads_left_out(comment_id, named=[], error=error)
    except Exception:
        logger.exception(
            "comment %s was refused, but its files could not be stamped; those rows are unmarked", comment_id
        )


def deliver_report(issue_id: str) -> bool:
    """:func:`_deliver_report`, with the batch boundary."""
    return _guarded("file", issue_id, lambda: _deliver_report(issue_id))


def deliver_comment_after_upload(comment_id: str) -> bool:
    """The upload route's trigger: deliver one comment, read fresh.

    **By id, not by the route's row**, because that row was read before the
    upload and a worker tick may have sent the comment since. A stale row
    passes every "already sent" check and re-sends the comment and all its
    files.

    **A file that landed after its comment went is recorded as left out.**
    The upload route accepts it — a retry on a failed chip, an API caller
    that announced nothing — and the queue will never send it, because the
    receiver can no longer draw it into a comment that is already written.
    Without the stamp that row would sit unsent and unmarked for ever.
    """

    def _one() -> bool:
        repo = _repo()
        comment = repo.get_comment(comment_id)
        if comment is None:
            return False
        if comment.get("external_comment_id"):
            if repo.mark_uploads_left_out(
                comment_id, named=None, error="not in the thread: uploaded after the comment had been sent"
            ):
                logger.warning("comment %s had already been sent when a file was uploaded onto it", comment_id)
            return True
        if comment.get("external_error"):
            # Refused for good: the same dead end as a sent comment, one
            # branch over, and nothing would ever send this file either.
            wordless = comment["external_error"] == _WORDLESS_COMMENT_ERROR
            _stamp_refused_comment_files(
                repo, comment_id, error=_WORDLESS_COMMENT_FILE_ERROR if wordless else _REFUSED_COMMENT_FILE_ERROR
            )
            return False
        return _deliver_comment(comment)

    return _guarded("comment", comment_id, _one)


def deliver_comment(comment: dict[str, Any], *, deadline: float | None = None) -> bool:
    """:func:`_deliver_comment`, with the batch boundary.

    ``deadline`` is the worker's tick budget (``time.monotonic()``), so a
    comment still owed several files stops before a send that would overrun
    it; the write paths pass none.
    """
    return _guarded("comment", str(comment.get("id")), lambda: _deliver_comment(comment, deadline=deadline))


def deliver_comment_by_id(comment_id: str) -> bool:
    def _one() -> bool:
        comment = _repo().get_comment(comment_id)
        return comment is not None and _deliver_comment(comment)

    return _guarded("comment", comment_id, _one)


# ---------------------------------------------------------------------------
# Uploads: the queue of files a comment is owed, drained ahead of the comments.
# ---------------------------------------------------------------------------

#: How many files one drain pass will send. Each is a request carrying up to
#: 4.7 MB of base64, so it is the inbound fetch's number rather than the
#: comment batch's; the per-row deadline is what actually protects a tick.
_UPLOAD_BATCH = 10

#: Held for one drain and never waited on — ``_ATTACHMENT_DRAIN_LOCK``'s
#: reasoning, for the same pile-up: selecting is not claiming, so two drains
#: together would send the same files twice.
_UPLOAD_DRAIN_LOCK = Lock()


def send_pending_uploads(
    *, limit: int = _UPLOAD_BATCH, deadline: float | None = None, first_row_always: bool = True
) -> int:
    """Send whatever files are due, and return how many the tracker now holds.

    **Why a queue of its own when a comment's delivery sends its files
    anyway.** That pass runs only for a thread's oldest unsent comment and
    stops at the first failure, so without this a comment's files would all
    be sent inline in the comment phase, against that phase's budget. Drained
    ahead of the comments, a comment's turn is usually one small request.
    Gate, lock and deadline rules are :func:`_drain`'s.

    The worker passes ``first_row_always=False``: inside a tick, a forced
    upload past the slice would spend the comments' time, and nothing is
    stranded by skipping it — a comment's own delivery sends the files it is
    owed, and the upload route triggers that on every upload.
    """
    # The repo is resolved inside the drain, after its credential gate: on an
    # instance without the Postgres backend that resolution raises.
    return _drain(
        _UPLOAD_DRAIN_LOCK,
        lambda: _repo().list_pending_uploads(limit=limit),
        lambda row, _deadline: _guarded(
            "comment_attachment", str(row.get("id")), lambda: _send_upload(row, _repo())[0].ok
        ),
        deadline=deadline,
        what="upload send",
        first_row_always=first_row_always,
    )


# ---------------------------------------------------------------------------
# Attachments: fetch the bytes a synced comment named, once, and store them.
# ---------------------------------------------------------------------------

_ATTACHMENT_BATCH = 10

_FIRST_FILE_GRACE_SECONDS = 120.0

#: Held for the length of one drain, and never waited on.
#:
#: Selecting from the queue does not claim (see
#: ``list_pending_attachments``), so two drains running together pick the same
#: rows and download the same files twice. One push task plus one worker tick
#: was the accepted case; a sweep pushing several batches in quick succession
#: schedules several drains, and each one also occupies a worker thread for as
#: long as the tracker takes. A non-blocking lock collapses that to one: a
#: second drain returns immediately and the rows it would have taken are still
#: pending for the next pass, which is exactly what the queue is for.
_ATTACHMENT_DRAIN_LOCK = Lock()


#: The largest file this instance will hold.
#:
#: **Not a mirror of the tracker's own ceiling**, which is the tracker's to
#: enforce and may change without this side hearing about it -- the same
#: cross-repo coupling `app/api/support.py` refuses for the size field.
#:
#: Checked THREE times, because the declared size is a number the tracker
#: supplied about a file an outsider uploaded and a peer that lies about it
#: would otherwise walk straight past the check:
#:
#: 1. against the ref's declared `size_bytes`, before the request is made at
#:    all, so an obviously-too-large file costs nothing;
#: 2. against the encoded string that came back, before it is decoded, which
#:    is what stops a lying peer's payload being copied a second time;
#: 3. against the decoded bytes, before they are written to disk.
#:
#: **What is still NOT bounded is the first read.** `_post` is shared with the
#: file and comment operations and is not streaming, so `resp.json()` has
#: already pulled the whole body into memory by the time any of this runs.
#: Bounding that means teaching `_post` to stream for one operation; the
#: threat model does not pay for it today, since the URL is operator
#: configuration behind the SSRF-safe client rather than anything a caller
#: chooses. Written down rather than implied, because an earlier version of
#: this comment claimed a memory bound that only the declared size enforced.
_MAX_FETCH_BYTES = 50_000_000


class _FetchStopped(Exception):
    def __init__(self, *, stamp: str | None = None, backoff: bool = True, file_fault: bool = True) -> None:
        super().__init__(stamp)
        self.stamp = stamp
        self.backoff = backoff
        self.file_fault = file_fault


def _count_is(value: Any, expected: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value == expected


def _attachment_get(row: dict[str, Any], offset: int | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "op": "attachment_get",
        "issue_id": row["issue_id"],
        "attachment_id": str(row["external_attachment_id"]),
    }
    if offset is not None:
        payload["offset"] = offset
    answer = _post(payload, op="attachment_get")
    if not isinstance(answer, SendResult):
        return answer
    if answer.permanent_error:
        raise _FetchStopped(stamp=answer.permanent_error)
    raise _FetchStopped(backoff=answer.attempted, file_fault=bool(offset))


def _decoded_piece(answer: dict[str, Any], attachment_id: str, owed: int) -> bytes:
    encoded: Any = answer.get("data_base64")
    if isinstance(encoded, str) and len(encoded) > (owed + 2) // 3 * 4:
        logger.warning(
            "support attachment %s came back as %d encoded characters with %d bytes owed; will retry",
            attachment_id,
            len(encoded),
            owed,
        )
        raise _FetchStopped()
    try:
        return base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        logger.warning("support attachment %s came back without decodable bytes; will retry", attachment_id)
        raise _FetchStopped() from None


def _piece_problem(answer: dict[str, Any], piece: bytes, offset: int, declared: int) -> str | None:
    end = offset + len(piece)
    next_offset = answer["next_offset"]
    if not _count_is(answer.get("offset"), offset):
        return "the answer is for another offset"
    if not _count_is(answer.get("size"), declared):
        return f"the answer gives a size other than the declared {declared} bytes"
    if end > declared:
        return "the piece runs past the end of the file"
    if next_offset is None:
        return None if end == declared else f"the file ends at {end} of {declared} bytes"
    if not piece or not _count_is(next_offset, end):
        return "the next offset does not follow the piece"
    return None


def _receive_attachment(row: dict[str, Any], out: BinaryIO, declared: int, deadline: float | None) -> int:
    attachment_id = str(row["id"])
    offset = 0
    while True:
        if offset and _near_deadline(deadline):
            logger.info(
                "support attachment %s stopped at its deadline after %d of %d bytes; it starts again later",
                attachment_id,
                offset,
                declared,
            )
            raise _FetchStopped()
        answer = _attachment_get(row, offset if declared else None)
        piece = _decoded_piece(answer, attachment_id, declared - offset)
        if "next_offset" not in answer:
            answer = {"offset": 0, "size": declared, "next_offset": None}
        problem = _piece_problem(answer, piece, offset, declared)
        if problem:
            logger.warning(
                "support attachment %s refused the answer at offset %d: %s; will retry",
                attachment_id,
                offset,
                problem,
            )
            raise _FetchStopped()
        out.write(piece)
        offset += len(piece)
        if answer["next_offset"] is None:
            return offset


_FETCH_WARN_ATTEMPTS = 10
_FETCH_GIVE_UP_ATTEMPTS = 17
_FETCH_GAVE_UP_ERROR = f"not fetched: {_FETCH_GIVE_UP_ATTEMPTS} attempts failed, so the instance stopped trying"


def _stamp_attachment(repo: Any, attachment_id: str, error: str) -> bool:
    if repo.mark_attachment_error(attachment_id, error=error):
        return True
    logger.info("support attachment %s was stored by another fetch; it is not stamped", attachment_id)
    return False


def _back_off_attachment(repo: Any, attachment_id: str, *, file_fault: bool) -> None:
    attempts, faults = repo.record_failed_attachment_fetch(
        attachment_id, base_seconds=_BACKOFF_BASE_SECONDS, max_seconds=_BACKOFF_MAX_SECONDS, file_fault=file_fault
    )
    if faults >= _FETCH_GIVE_UP_ATTEMPTS:
        if not _stamp_attachment(repo, attachment_id, _FETCH_GAVE_UP_ERROR):
            return
        logger.error(
            "support attachment %s failed %d times (%d of them its own); giving up, it is stamped and not fetched again",
            attachment_id,
            attempts,
            faults,
        )
        return
    logger.log(
        logging.WARNING if attempts >= _FETCH_WARN_ATTEMPTS else logging.INFO,
        "support attachment %s failed (attempt %d, %d of %d toward giving up); backing off",
        attachment_id,
        attempts,
        faults,
        _FETCH_GIVE_UP_ATTEMPTS,
    )


def _fetch_attachment(row: dict[str, Any], *, deadline: float | None = None) -> bool:
    """Fetch one file's bytes and record where they landed.

    Returns whether the bytes are now stored. Every other outcome leaves the
    row fetchable or stamps it, exactly as the report and comment paths do:

    * A permanent refusal -> ``fetch_error``. The tracker has said this file
      will never be handed over — it is past the response ceiling it enforces,
      or it is gone — and retrying cannot change that.

    **Safe to call twice.** The tracker's fetch operation reads; it writes
    nothing and holds no state, so a crash between a successful response and
    the row being marked costs one repeated download and nothing else.
    """
    from app.api.issues import attachment_dir, attachment_rel_path, publishing

    attachment_id = str(row["id"])
    issue_id = str(row["issue_id"])
    external_id = str(row["external_attachment_id"])
    repo = _repo()

    if not ATTACHMENT_ID_RE.match(external_id):
        logger.error(
            "support attachment %s has an id this instance will not put on disk; stamping it rather "
            "than retrying a value that cannot become valid",
            attachment_id,
        )
        _stamp_attachment(repo, attachment_id, "unusable attachment id from support intake")
        return False

    declared = int(row.get("size_bytes") or 0)
    if declared > _MAX_FETCH_BYTES:
        logger.warning(
            "support attachment %s declares %d bytes, over the %d this instance will fetch; "
            "stamping it so the thread names the file instead",
            attachment_id,
            declared,
            _MAX_FETCH_BYTES,
        )
        _stamp_attachment(repo, attachment_id, f"{declared} bytes is over the {_MAX_FETCH_BYTES} byte fetch limit")
        return False

    try:
        with publishing(attachment_dir(issue_id), external_id) as tmp, tmp.open("wb") as out:
            received = _receive_attachment(row, out, declared, deadline)
    except _FetchStopped as stopped:
        if stopped.stamp is not None:
            _stamp_attachment(repo, attachment_id, stopped.stamp)
        elif stopped.backoff:
            _back_off_attachment(repo, attachment_id, file_fault=stopped.file_fault)
        return False
    except OSError:
        logger.warning("support attachment %s could not be written to disk", attachment_id, exc_info=True)
        _back_off_attachment(repo, attachment_id, file_fault=False)
        return False

    if not repo.mark_attachment_stored(attachment_id, stored_path=attachment_rel_path(issue_id, external_id)):
        # Support removed the file while this fetch was in flight. The row
        # stays a tombstone, and the bytes that raced in come back off: the
        # removal's own unlink ran before they existed. Every row naming this
        # id on this report was removed together, so nothing else reads them.
        from src.repositories.issue_reports_pg import unlink_removed_files

        unlink_removed_files(issue_id, [("issue_comment_attachments", external_id)])
        logger.info("support attachment %s was removed during its fetch; the bytes were discarded", attachment_id)
        return False
    logger.info("support attachment %s stored (%d bytes)", attachment_id, received)
    return True


def fetch_attachment(row: dict[str, Any], *, deadline: float | None = None) -> bool:
    """:func:`_fetch_attachment`, with the batch boundary."""
    return _guarded("attachment_get", str(row.get("id")), lambda: _fetch_attachment(row, deadline=deadline))


def _drain(
    lock: Lock,
    read: Any,
    one: Any,
    *,
    deadline: float | None,
    what: str,
    first_row_always: bool = True,
    first_row_grace: float = 0.0,
) -> int:
    """Run one queue drain: gate, lock, read, then ``one`` per row until done.

    The shared scaffold of :func:`fetch_pending_attachments` and
    :func:`send_pending_uploads`, written once so a fix to either rule below
    reaches both queues. Returns how many rows ``one`` reported as done.

    **Gated on the outbound credentials**, because both queues ride them.

    **The lock is never waited on**: a drain already running will take these
    rows, and a second thread blocking here would be the pile-up this exists
    to stop. Selecting is not claiming, so two drains together would repeat
    each other's work.

    **The deadline is checked per row, and against the time one call can
    take** (:func:`_near_deadline`): each is a whole file against
    ``_TIMEOUT_SECONDS``, so a plain ``>= deadline`` would start one with a
    millisecond left and overrun by the full timeout.

    **Never before the first row, though**, or a short retry interval strands
    the queue for ever. The worker gives a tick ``retry_interval * 0.6`` and
    ``retry_interval_seconds`` can return as little as 60 (any positive value,
    rounded up to whole minutes), which leaves a budget barely over the
    margin, and a budget under it would make the test
    true on entry, every tick would break before doing anything, and nothing
    would ever drain.

    ``first_row_always=False`` drops that guarantee, for a caller whose later
    phases need the time more than this queue needs the one call — and that
    has another way to reach its rows (see :func:`send_pending_uploads`).
    """
    if not support_config.outbound_can_reach_tracker():
        return 0
    if not lock.acquire(blocking=False):
        return 0
    try:
        try:
            rows = read()
        except Exception:
            logger.exception("support %s queue could not be read; nothing done this pass", what)
            return 0
        done = 0
        for position, row in enumerate(rows):
            bounded = bool(position) or not first_row_always
            if bounded and _near_deadline(deadline):
                logger.info("support %s stopped at its deadline; the rest stays queued", what)
                break
            row_deadline = deadline
            if not bounded and deadline is not None:
                row_deadline = max(deadline, time.monotonic() + first_row_grace)
            if one(row, row_deadline):
                done += 1
        return done
    finally:
        lock.release()


def fetch_pending_attachments(
    *, limit: int = _ATTACHMENT_BATCH, deadline: float | None = None, first_row_always: bool = True
) -> int:
    """Fetch whatever files are due, and return how many landed.

    Both triggers call this, the same way both call :func:`deliver_report`:
    the receiver schedules it as a background task the moment a push adds
    refs, so a reporter watching the thread does not wait for a worker tick,
    and the ``support-sync`` worker calls it for whatever that attempt did
    not finish.

    **Gated on the outbound credentials**, because the fetch rides them. An
    instance that receives pushes but sends nothing has no way to ask for the
    bytes, and its thread shows the filenames without the pictures — which is
    why the refs are stored regardless of whether the fetch can run.
    """
    return _drain(
        _ATTACHMENT_DRAIN_LOCK,
        lambda: _repo().list_pending_attachments(limit=limit),
        lambda row, row_deadline: fetch_attachment(row, deadline=row_deadline),
        deadline=deadline,
        what="attachment fetch",
        first_row_always=first_row_always,
        first_row_grace=_FIRST_FILE_GRACE_SECONDS,
    )
