from datetime import UTC, datetime, timedelta

QUEUED = "queued"
SENDING = "sending"
RETRY = "retry"
SENT = "sent"
FAILED = "failed"
EXPIRED = "expired"
STALE = "stale"
COALESCED = "coalesced"
UNAVAILABLE = "unavailable"
SUPPRESSED_PRESENT = "suppressed_present"
SUPPRESSED_RESOLVED = "suppressed_resolved"
SUPPRESSED_PREFERENCE = "suppressed_preference"
SUPPRESSED_BURST = "suppressed_burst"

INBOX_PUSH_PENDING = "pending"
INBOX_PUSH_DONE = "done"
INBOX_EXCLUDED_KINDS = frozenset(
    {"chat_approval", "chat_question", "computer_hand_request", "agent_schedule_attention"}
)
INBOX_QUIET_HOURS = 24
CAPABILITY_STRUCTURED = "structured_v1"
CAPABILITY_APPROVAL_ACTIONS = "approval_actions_v1"
KNOWN_CAPABILITIES = frozenset({CAPABILITY_STRUCTURED, CAPABILITY_APPROVAL_ACTIONS})
ALERT_EVERYTHING = "everything"
ALERT_NEEDS_YOU = "needs_you"

CLAIMED = "claimed"
MISSING = "missing"
NOT_CLAIMABLE = "not_claimable"
SUPERSEDED = "superseded"

CLAIM_STALE_S = 300
BURST_WINDOW_S = 60
LEDGER_RETENTION = timedelta(days=30)
PRUNE_BATCH = 500
RECONCILE_AFTER_S = 60


def is_claimable(status: str, claimed_at: datetime | None, now: datetime) -> bool:
    if status in (QUEUED, RETRY):
        return True
    if status != SENDING or claimed_at is None:
        return False
    claimed = claimed_at if claimed_at.tzinfo is not None else claimed_at.replace(tzinfo=UTC)
    return now - claimed > timedelta(seconds=CLAIM_STALE_S)
