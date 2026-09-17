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
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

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

#: Statuses that mean "this will never succeed": the payload is wrong, or the
#: thing it refers to is gone. ``429``/``408`` are deliberately absent — they
#: are the server asking for a later attempt, which is the opposite.
_PERMANENT_STATUSES = frozenset({400, 404, 405, 409, 410, 413, 415, 422})


@dataclass(frozen=True)
class SendResult:
    """What one send attempt means for the row that triggered it.

    ``ok`` -> record the identifier. ``permanent_error`` set -> record it and
    stop retrying. Neither -> write nothing and let the queue hold the row.
    """

    ok: bool
    external_id: str | None = None
    permanent_error: str | None = None


def _intake_url() -> str:
    return support_config.intake_url()


def _redact(url: str) -> str:
    """``scheme://host`` only.

    An intake URL can carry a token in its PATH — a Forge web trigger does
    exactly that — so the path is as sensitive as the bearer token and must
    never reach a log. Same rule as
    ``services/telegram_bot/sender.py::_redact_url``.
    """
    try:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}" if parts.netloc else "(malformed url)"
    except Exception:  # noqa: BLE001 - redaction must never raise on a log path
        return "(unparseable url)"


def _iso(value: Any) -> str | None:
    """An ISO-8601 timestamp WITH an offset, or ``None``.

    A naive value is read as UTC rather than dropped: these come from
    ``timestamptz`` columns and are already aware in practice, so a naive one
    means a caller built a row by hand. The receiving side refuses a naive
    timestamp outright, and being refused for a missing offset is a worse
    answer than assuming the column's own timezone.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return aware.isoformat()
    return str(value)


def _classify(status: int, url: str, op: str) -> SendResult:
    """Turn a non-2xx answer into a retry decision.

    **An auth failure is transient, and that is the deliberate part.** A bad
    or unregistered intake secret rejects every report on the instance, not
    this one. Recording it permanently would walk the entire queue stamping
    ``external_error`` on every row, and an operator who then fixed the
    secret would be left with a backlog nothing retries and nothing to
    explain it. The configuration is what is broken; the reports are fine.
    """
    if status in _PERMANENT_STATUSES:
        logger.warning("support %s refused permanently: %s (host %s)", op, status, _redact(url))
        return SendResult(ok=False, permanent_error=f"{status} from support intake")
    if status in (401, 403):
        logger.error(
            "support %s rejected with %s — check AGNES_SUPPORT_INTAKE_SECRET (host %s). "
            "Left in the queue on purpose: this is instance configuration, not the report.",
            op,
            status,
            _redact(url),
        )
    else:
        logger.warning("support %s failed with %s; will retry (host %s)", op, status, _redact(url))
    return SendResult(ok=False)


def _post(payload: dict[str, Any], *, op: str) -> tuple[dict[str, Any] | None, SendResult | None]:
    """POST one operation. Returns ``(body, None)`` or ``(None, failure)``.

    The secret rides the ``Authorization`` header, never the URL: a query
    string lands in every access log between here and the tracker
    (``CONTRIBUTING.md`` -> security invariants).
    """
    url, secret = _intake_url(), support_config.intake_secret()
    if not url or not secret:
        # Not an error: an instance that configures no tracker simply does
        # not mirror. Silent by design — logging per report would fill the
        # log of every instance that has never turned this on.
        return None, SendResult(ok=False)
    try:
        resp = httpx.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {secret}", "Content-Type": "application/json"},
            timeout=_TIMEOUT_SECONDS,
        )
    except Exception:  # noqa: BLE001 - every transport failure is retryable
        logger.warning("support %s could not reach the tracker (host %s); will retry", op, _redact(url))
        return None, SendResult(ok=False)

    if not (200 <= resp.status_code < 300):
        return None, _classify(resp.status_code, url, op)
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - a success that is not JSON is not a delivery
        logger.warning("support %s got a non-JSON success (host %s); will retry", op, _redact(url))
        return None, SendResult(ok=False)
    if not isinstance(body, dict):
        logger.warning("support %s got a non-object success (host %s); will retry", op, _redact(url))
        return None, SendResult(ok=False)
    return body, None


def _screenshot_bytes(row: dict[str, Any]) -> bytes | None:
    """The reporter's screenshot, if one was attached and still on disk.

    Best effort by design: a missing or unreadable file must not stop the
    report reaching support. The local cap (3 MiB, ``app/api/issues.py``) is
    already below the tracker's own limit, so no size check is duplicated
    here — the upload side cannot produce one too large for the far side.
    """
    rel = row.get("screenshot_path")
    if not rel:
        return None
    try:
        from app.utils import get_data_dir

        base = Path(get_data_dir()).resolve()
        target = (base / str(rel)).resolve()
        # The path comes from our own column, but it is still a path built
        # from a stored string: contain it before reading.
        if not target.is_relative_to(base) or not target.is_file():
            return None
        return target.read_bytes()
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

    body, failure = _post(payload, op="file")
    if failure is not None:
        return failure
    assert body is not None
    key = str(body.get("issue_key") or "").strip()
    if not key:
        # Not a success: with no key the report is not linked, and recording
        # one anyway would drop it out of the queue unfiled for ever.
        logger.warning("support file returned no issue_key for %s; will retry", row["id"])
        return SendResult(ok=False)
    return SendResult(ok=True, external_id=key)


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
    body, failure = _post(payload, op="comment")
    if failure is not None:
        return failure
    assert body is not None
    external_id = str(body.get("external_comment_id") or "").strip()
    if not external_id:
        # The id IS the echo guard. Calling this delivered would leave the
        # comment with no `external_comment_id`, so the next inbound push
        # re-imports it and the reporter sees their own words twice.
        #
        # Retryable, not permanent: the likeliest cause is a tracker
        # deployment still emitting the field under its pre-rename name,
        # which a redeploy fixes — see the support-intake TODO, "Deploy
        # ordering between the two repos".
        logger.warning("support comment returned no external_comment_id for %s; will retry", comment["id"])
        return SendResult(ok=False)
    return SendResult(ok=True, external_id=external_id)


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
    the time it gets here. A send decided from stale state is a duplicate
    ticket, which the reporter sees as two emails.

    The ``cutover_at`` check is repeated here even though
    ``list_pending_reports`` already applies it. The write path does not go
    through that query at all, so this is the only thing standing between a
    misconfigured instance and mailing every historical reporter — and it is
    cheap.
    """
    row = _repo().get(issue_id)
    if row is None:
        return False
    if row.get("external_key"):
        return True  # already filed; nothing to do and nothing to re-send
    if row.get("external_error"):
        return False  # out of the queue until a human clears it
    cutover = support_config.cutover_at()
    created = row.get("created_at")
    if cutover is None or (created is not None and created < cutover):
        return False

    result = post_file(row)
    if result.ok and result.external_id:
        _repo().mark_external_filed(issue_id, external_key=result.external_id)
        from src.audit_helpers import log_safe

        log_safe(
            user_id=None,
            action="issue.external_filed",
            resource=issue_id,
            params={"external_key": result.external_id},
        )
        return True
    if result.permanent_error:
        _repo().mark_external_error(issue_id, error=result.permanent_error)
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
    if comment.get("external_comment_id") or comment.get("external_error"):
        return bool(comment.get("external_comment_id"))
    if comment.get("author_kind") != "reporter":
        # Attribution on the wire is built from the reporter, so sending an
        # admin's reply here would put their words under the reporter's
        # name. Widening this needs an author on the contract first.
        return False
    issue = _repo().get(str(comment["issue_id"]))
    if issue is None or not issue.get("external_key"):
        return False

    result = post_comment(comment)
    if result.ok and result.external_id:
        _repo().mark_comment_external(str(comment["id"]), external_comment_id=result.external_id)
        return True
    if result.permanent_error:
        _repo().mark_comment_external_error(str(comment["id"]), error=result.permanent_error)
    return False
