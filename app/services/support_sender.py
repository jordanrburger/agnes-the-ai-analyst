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

import base64
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import Any

import httpx

from app import support_config

logger = logging.getLogger(__name__)

#: The contract this instance speaks outbound. Matches the receiver's own
#: ``CONTRACT_VERSION``; they are the two directions of one agreement.
CONTRACT_VERSION = 1

#: Bounded so a hung tracker cannot pin a worker thread or a background task.
#: Generous enough for the file call, which creates a ticket and may upload an
#: attachment on the far side.
_TIMEOUT_SECONDS = 30.0

#: FALLBACK only — the tracker states its own intent (see ``_classify``), and
#: this is for a peer that answers without a body. Statuses that mean "this
#: will never succeed": the payload is wrong, or the thing it refers to is
#: gone. ``408``/``429`` are deliberately absent, being the server asking for
#: a later attempt.
#:
#: ``409`` is absent too, and deliberately: the INBOUND half of this same
#: mirror answers ``409 apply_conflict`` to mean "a concurrent write won,
#: re-push" (``app/api/support.py``). One feature must not read one status two
#: ways, so a bare 409 here is retried rather than stamped.
_PERMANENT_STATUSES = frozenset({400, 404, 405, 410, 413, 415, 422})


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
    """
    global _shared_client
    with _client_lock:
        if _shared_client is None:
            from src.net.ssrf_safe_client import build_client

            _shared_client = build_client(timeout=_TIMEOUT_SECONDS, https_only=False)
        return _shared_client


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
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def _classify(status: int, body: Any, url: str, op: str) -> SendResult:
    """Turn a non-2xx answer into a retry decision.

    **The tracker's own ``retryable`` flag wins when it sends one.** Its error
    contract carries ``{"ok": false, "error": <code>, "retryable": <bool>}``,
    so inferring intent from the status number would be second-guessing a peer
    that already said what it meant — and the two disagree in practice, since
    this feature's own inbound half uses ``409`` for "retry" while a generic
    status table reads 4xx as fatal. The table below is the fallback for an
    answer with no body (a proxy, a gateway, a crash).

    **An auth failure is retried anyway, and that overrides the flag.** The
    tracker marks ``unauthorized`` non-retryable, reasonably from where it
    sits: the secret it was handed does not resolve. From here the blast
    radius is what matters — a wrong or not-yet-registered intake secret
    rejects EVERY report on the instance, so honoring that flag would walk the
    whole queue stamping ``external_error``, and the operator who then fixed
    the secret would be left with a silent backlog nothing retries. The
    tracker's own file makes exactly this argument about a stale permission
    set (``RETRYABLE_JIRA_STATUSES``); it simply does not apply it to its own
    401. Retrying a genuinely dead secret costs one request per tick and logs
    loudly every time.
    """
    if status in (401, 403):
        logger.error(
            "support %s rejected with %s — check AGNES_SUPPORT_INTAKE_SECRET (host %s). "
            "Left in the queue on purpose: this is instance configuration, not the report.",
            op,
            status,
            _redact(url),
        )
        return SendResult()

    retryable = body.get("retryable") if isinstance(body, dict) else None
    if retryable is True:
        logger.warning("support %s failed with %s; the tracker says retry (host %s)", op, status, _redact(url))
        return SendResult()
    permanent = retryable is False or (retryable is None and status in _PERMANENT_STATUSES)
    if permanent:
        code = body.get("error") if isinstance(body, dict) else None
        detail = f"{status} {code}" if code else str(status)
        logger.warning("support %s refused permanently: %s (host %s)", op, detail, _redact(url))
        return SendResult(permanent_error=f"{detail} from support intake")
    logger.warning("support %s failed with %s; will retry (host %s)", op, status, _redact(url))
    return SendResult()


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
        return SendResult()

    # The same egress gate the credentialed remote ATTACH and the
    # conversation-export sink use (security playbook: gate credential egress
    # with a host allowlist). `intake_url` falls back to `instance.yaml`,
    # which is admin-writable at runtime through /admin/server-config, so the
    # destination is operator-controlled and a bearer secret is the payload —
    # the exact shape that allowlist exists for. Checked BEFORE the secret is
    # attached, and retryable rather than permanent: an allowlist that has
    # not been updated yet is configuration, not a bad report.
    from src.orchestrator_security import is_attach_host_allowed

    if not is_attach_host_allowed(url):
        logger.error(
            "support %s destination is not in AGNES_REMOTE_ATTACH_HOST_ALLOWLIST (host %s); not sending",
            op,
            _redact(url),
        )
        return SendResult()

    try:
        resp = _client().post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
        )
    except Exception:  # noqa: BLE001 - every transport failure is retryable
        logger.warning("support %s could not reach the tracker (host %s); will retry", op, _redact(url))
        return SendResult()

    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - an answer that is not JSON carries no intent
        body = None

    if not (200 <= resp.status_code < 300):
        return _classify(resp.status_code, body, url, op)
    if not isinstance(body, dict):
        # A success that is not a JSON object is not a delivery: a proxy's
        # HTML "OK" page would otherwise be read as a filed report.
        logger.warning("support %s got a non-object success (host %s); will retry", op, _redact(url))
        return SendResult()
    return body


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
    if not row.get("screenshot_path"):
        return None
    try:
        from app.api.issues import _screenshot_dir

        path = _screenshot_dir(str(row["id"])) / "screenshot.png"
        return path.read_bytes() if path.is_file() else None
    except Exception:  # noqa: BLE001 - a screenshot is never worth failing the send
        logger.warning("could not read screenshot for issue %s; filing without it", row.get("id"))
        return None


def post_file(row: dict[str, Any]) -> SendResult:
    """File one report on the tracker. Returns its key on success."""
    context = dict(row.get("context_json") or {})
    if row.get("page_url"):
        context["page_url"] = row["page_url"]
    payload: dict[str, Any] = {
        "contract_version": CONTRACT_VERSION,
        "op": "file",
        "issue": {
            "id": row["id"],
            "number": row.get("number"),
            "title": row.get("title"),
            "body": row.get("body"),
            "kind": row.get("kind"),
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

    return _delivered_id(_post(payload, op="file"), "issue_key", op="file", ref=row["id"])


def post_comment(comment: dict[str, Any]) -> SendResult:
    """Send one reporter comment. Returns the tracker's comment id."""
    payload = {
        "contract_version": CONTRACT_VERSION,
        "op": "comment",
        "issue_id": comment["issue_id"],
        "comment": {
            "id": comment["id"],
            "body": comment.get("body"),
            "created_at": _iso(comment.get("created_at")),
        },
    }
    return _delivered_id(_post(payload, op="comment"), "external_comment_id", op="comment", ref=comment["id"])


# ---------------------------------------------------------------------------
# Delivery: read, send, record. The layer both triggers share.
# ---------------------------------------------------------------------------


def _repo() -> Any:
    from src.repositories import issue_reports_repo

    return issue_reports_repo()


def deliver_report(issue_id: str) -> bool:
    """File one report if it still needs filing. Safe to call twice.

    Every precondition is re-checked HERE rather than trusted from the
    caller, because the two callers see different-aged facts: the write
    path's background task runs after its response and may be beaten to the
    row by a worker tick, and the worker's own queue read is a moment old by
    the time it gets here.

    **These checks NARROW the race; they do not close it.** This is
    check-then-act — two callers can both pass the read and both POST — and
    what actually prevents a duplicate ticket is the receiving side keying
    idempotency on the Agnes id, which answers the second call with a replay.
    Closing it here would take a guarded claim (one ``UPDATE … WHERE
    external_key IS NULL … RETURNING``, the way ``resolve()`` settles its own
    race) and a column to claim into. Worth doing if far-side idempotency
    ever weakens; not worth a migration while it holds.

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
    cutover = support_config.cutover_at()
    # `created_at` is NOT NULL, so this reads the column directly rather than
    # guarding it. The guard it replaces defaulted a missing value to SEND,
    # which is the one outcome the cutover exists to prevent.
    if cutover is None or row["created_at"] < cutover:
        return False

    result = post_file(row)
    if result.ok and result.external_id:
        repo.mark_external_filed(issue_id, external_key=result.external_id)
        from src.audit_helpers import log_safe

        log_safe(
            user_id=None,
            action="issue.external_filed",
            resource=issue_id,
            params={"external_key": result.external_id},
        )
        return True
    if result.permanent_error:
        repo.mark_external_error(issue_id, error=result.permanent_error)
    return False


def deliver_comment(comment: dict[str, Any]) -> bool:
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
    if comment.get("author_kind") != "reporter":
        # Attribution on the wire is built from the reporter, so sending an
        # admin's reply here would put their words under the reporter's
        # name. Widening this needs an author on the contract first.
        return False
    repo = _repo()
    issue = repo.get(str(comment["issue_id"]))
    if issue is None or not issue.get("external_key"):
        return False

    result = post_comment(comment)
    if result.ok and result.external_id:
        repo.mark_comment_external(str(comment["id"]), external_comment_id=result.external_id)
        return True
    if result.permanent_error:
        repo.mark_comment_external_error(str(comment["id"]), error=result.permanent_error)
    return False
