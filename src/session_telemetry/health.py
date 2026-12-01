from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repositories import (
    access_token_repo,
    client_sessions_repo,
    otlp_inbox_repo,
    telemetry_health_repo,
    user_group_members_repo,
    user_groups_repo,
    users_repo,
)
from src.service_accounts import HUMAN_KIND
from src.session_telemetry.inbox import inbox_limit_bytes, store_first_enabled
from src.session_telemetry.ledger import (
    BUCKET_UPPER_MS,
    FLUSH_INTERVAL_SECONDS,
    OTHER_SCHEME,
    OUTCOMES,
    REFUSED_OUTCOMES,
    RETENTION_DAYS,
)
from src.session_telemetry.ownership import mask_hints
from src.session_telemetry.policy import required_group_names
from src.session_telemetry.suggestions import add_suggestions

WINDOWS: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
DEFAULT_WINDOW = "24h"
WINDOW_WORDS = {"1h": "hour", "24h": "24 hours", "7d": "7 days", "30d": "30 days"}
STEP_SECONDS = {"1h": 60, "24h": 3600, "7d": 3600, "30d": 3600}
WEEK = timedelta(days=7)

HOT_UTILISATION = 0.6
HOT_WAIT_MS = 1000
HOT_MINUTES = 3
BEHIND_JOBS_SECONDS = 120
INBOX_FILLING_SHARE = 0.5
LISTED_PEOPLE = 20
LISTED_IDENTITIES = 10
LISTED_TOKENS = 30

REASON_TEXT = {
    "no_header": "No Authorization header was sent",
    "malformed_header": "The Authorization header is not a Bearer token",
    "no_token": "No usable token was sent",
    "invalid_token": "The token is not one this server issued",
    "pat_expired": "The token has expired",
    "token_expired": "The token has expired",
    "data_app_viewer_token_expired": "The data app viewer token has expired",
    "wrong_token_type": "This kind of token is not accepted here",
    "mcp_oauth_token_inactive": "The MCP connection is no longer active",
    "channel_session_token_required": "The token is not valid for a channel session",
    "pat_parent_revoked": "The parent token was revoked",
    "pat_revoked": "The token was revoked",
    "pat_unknown": "The token is not on record",
    "pat_mismatch": "The token does not match the one on record",
    "user_not_found": "The token's account no longer exists",
    "deactivated": "The token's account is deactivated",
    "session_revoked": "The sign-in was revoked",
    "pat_scope_forbidden": "The token's scope is not accepted here",
    "not_account_credential": "This kind of token is not accepted here",
}

UNAUTHORIZED_PHRASES = {
    "no_header": "sent no Authorization header",
    "malformed_header": "sent an Authorization header that is not a Bearer token",
    "no_token": "sent no usable token",
}
TOKEN_REFUSED_PHRASE = "came with a token the server refuses"
SCHEME_TEXT = {
    "": "The Authorization header holds a bare value with no scheme",
    "Bearer": "The Authorization header says Bearer but carries no token",
    OTHER_SCHEME: "The Authorization header uses a scheme the server does not know",
}

OUTCOME_EVIDENCE = {
    "busy": "Refused because every slot stayed taken for too long",
    "db_unavailable": "Refused because the database did not answer in time",
    "inbox_full": "Refused because the inbox of waiting batches was full",
    "client_gone_lost": "The client left before Agnes confirmed the batch was saved",
    "too_large": "Refused because the batch was larger than the limit",
    "undecodable": "Refused because the batch could not be decoded",
}

PROCESSING_EVIDENCE = {
    "processing_failed": "Stored batches that could not be processed and wait in the inbox",
    "processing_undecodable": "Stored batches that could not be decoded and wait in the inbox",
}

BLIND_SPOTS: tuple[dict[str, str], ...] = (
    {
        "title": "Batches the client never sent",
        "text": (
            "A laptop that slept, a network that was down, a full exporter queue or a flush cut short at exit "
            "leave nothing for Agnes to count. Missing events are not measured yet."
        ),
    },
    {
        "title": "The last batch of a session, or a whole lost session",
        "text": "Nothing arrives after them, so nothing shows a gap. An uploaded transcript is the only independent check.",
    },
    {
        "title": "Codex",
        "text": "Codex sends no event counter, so its completeness cannot be measured.",
    },
    {
        "title": "Requests the reverse proxy answered itself",
        "text": (
            "While Agnes is down or restarting, the proxy answers 502 or 504 and Agnes never sees the request. "
            "The exporter retries for about 10 seconds, so a short restart loses nothing."
        ),
    },
    {
        "title": "Requests where the client left",
        "text": (
            "Stored means the batch was saved before the client gave up. Lost means Agnes did not confirm it was "
            "saved; it may still have been."
        ),
    },
    {
        "title": "A process that stops",
        "text": f"Counts are written every {int(FLUSH_INTERVAL_SECONDS)} seconds. A process that dies loses the last few.",
    },
)


@dataclass(frozen=True)
class Period:
    window: str
    since: datetime
    until: datetime

    @property
    def minutes(self) -> int:
        return int((self.until - self.since).total_seconds() // 60)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("telemetry_health"))


def period_for(window: str, now: datetime | None = None) -> Period:
    at = (now or datetime.now(UTC)).astimezone(UTC)
    until = at.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return Period(window, until - WINDOWS[window], until)


def receiver_limits() -> tuple[int, int]:
    from app.api import otlp

    return otlp._MAX_CONCURRENT, int(otlp._SLOT_WAIT_SECONDS * 1000)


def histogram_percentile(histogram: list[int], percentile: float) -> tuple[int | None, bool]:
    total = sum(histogram)
    if total == 0:
        return None, False
    target = total * percentile
    seen = 0
    for index, count in enumerate(histogram):
        seen += count
        if seen >= target:
            return (BUCKET_UPPER_MS[index], False) if index < len(BUCKET_UPPER_MS) else (BUCKET_UPPER_MS[-1], True)
    return BUCKET_UPPER_MS[-1], True


def _timing(histogram: list[int], total_ms: int, peak_ms: int) -> dict[str, Any]:
    measured = sum(histogram)
    p95, over = histogram_percentile(histogram, 0.95)
    return {
        "measured": measured,
        "mean_ms": round(total_ms / measured) if measured else None,
        "p95_ms": p95,
        "p95_over": over,
        "max_ms": peak_ms if measured else None,
    }


def _per_minute(load_rows: list[dict[str, Any]], slots: int) -> dict[datetime, dict[str, Any]]:
    capacity_ms = slots * 60_000
    minutes: dict[datetime, dict[str, Any]] = {}
    for row in load_rows:
        entry = minutes.setdefault(
            row["minute"], {"requests": 0, "utilisation": 0.0, "wait_ms_max": 0, "ingest_ms_max": 0}
        )
        entry["requests"] += row["requests"]
        entry["utilisation"] = max(entry["utilisation"], row["busy_ms"] / capacity_ms)
        entry["wait_ms_max"] = max(entry["wait_ms_max"], row["wait_ms_max"])
        entry["ingest_ms_max"] = max(entry["ingest_ms_max"], row["ingest_ms_max"])
    return minutes


def _is_hot(entry: dict[str, Any]) -> bool:
    return entry["utilisation"] >= HOT_UTILISATION or entry["wait_ms_max"] >= HOT_WAIT_MS


def _peak(minutes: dict[datetime, dict[str, Any]]) -> dict[str, Any]:
    if not minutes:
        return {"utilisation": 0.0, "wait_ms_max": 0, "ingest_ms_max": 0, "requests_per_minute": 0, "at": None}
    busiest = max(minutes, key=lambda minute: minutes[minute]["utilisation"])
    return {
        "utilisation": round(minutes[busiest]["utilisation"], 4),
        "wait_ms_max": max(entry["wait_ms_max"] for entry in minutes.values()),
        "ingest_ms_max": max(entry["ingest_ms_max"] for entry in minutes.values()),
        "requests_per_minute": max(entry["requests"] for entry in minutes.values()),
        "at": busiest,
    }


def _lock_waits(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"peak_waiters": 0, "longest_ms": 0, "minutes": 0, "peak_at": None}
    peak = max(rows, key=lambda row: (row["waiters"], row["longest_ms"]))
    return {
        "peak_waiters": int(peak["waiters"]),
        "longest_ms": max(int(row["longest_ms"]) for row in rows),
        "minutes": len(rows),
        "peak_at": peak["minute"],
    }


def _headroom(
    period: Period,
    load_rows: list[dict[str, Any]],
    timing: dict[str, Any],
    total: int,
    busy: int,
    lock_rows: list[dict[str, Any]],
) -> dict:
    slots, wait_limit_ms = receiver_limits()
    week_start = period.until - WEEK
    in_period = [row for row in load_rows if period.since <= row["minute"] < period.until]
    in_week = [row for row in load_rows if row["minute"] >= week_start]
    minutes = _per_minute(in_period, slots)
    peak = _peak(minutes)
    week_peak = _peak(_per_minute(in_week, slots))
    return {
        "slots_per_process": slots,
        "wait_limit_ms": wait_limit_ms,
        "thresholds": {"utilisation": HOT_UTILISATION, "wait_ms": HOT_WAIT_MS, "minutes": HOT_MINUTES},
        "requests_per_minute": {"mean": round(total / max(period.minutes, 1), 2), "peak": peak["requests_per_minute"]},
        "utilisation": {"peak": peak["utilisation"], "peak_at": peak["at"]},
        "hot_minutes": sum(1 for entry in minutes.values() if _is_hot(entry)),
        "busy_share": round(busy / total, 4) if total else 0.0,
        "lock_waits": _lock_waits(lock_rows),
        "wait": _timing(timing["wait_histogram"], timing["wait_ms_sum"], peak["wait_ms_max"]),
        "ingest": _timing(timing["ingest_histogram"], timing["ingest_ms_sum"], peak["ingest_ms_max"]),
        "week": {
            "utilisation_peak": week_peak["utilisation"],
            "wait_ms_max": week_peak["wait_ms_max"],
            "ingest_ms_max": week_peak["ingest_ms_max"],
            "requests_per_minute_peak": week_peak["requests_per_minute"],
        },
        "_minutes": minutes,
    }


def _series(
    period: Period,
    outcome_rows: list[dict[str, Any]],
    minutes: dict[datetime, dict[str, Any]],
    lock_rows: list[dict[str, Any]],
) -> list[dict]:
    step = STEP_SECONDS[period.window]
    first = int(period.since.timestamp() // step) * step
    last = int((period.until.timestamp() - 1) // step) * step
    points: dict[int, dict[str, Any]] = {
        t: {
            "bucket": datetime.fromtimestamp(t, UTC),
            "outcomes": {name: 0 for name in OUTCOMES},
            "utilisation": 0.0,
            "wait_ms_max": 0,
            "lock_waiters": 0,
        }
        for t in range(first, last + 1, step)
    }
    for row in outcome_rows:
        point = points.get(int(row["bucket"].timestamp()))
        if point is not None and row["outcome"] in point["outcomes"]:
            point["outcomes"][row["outcome"]] += int(row["requests"])
    for minute, entry in minutes.items():
        point = points.get(int(minute.timestamp() // step) * step)
        if point is not None:
            point["utilisation"] = round(max(point["utilisation"], entry["utilisation"]), 4)
            point["wait_ms_max"] = max(point["wait_ms_max"], entry["wait_ms_max"])
    for row in lock_rows:
        point = points.get(int(row["minute"].timestamp() // step) * step)
        if point is not None:
            point["lock_waiters"] = max(point["lock_waiters"], int(row["waiters"]))
    return [points[t] for t in sorted(points)]


def _freshness(now: datetime, backlog: dict, jobs: dict) -> dict[str, Any]:
    oldest = backlog["oldest_received_at"]
    lag = max(0, int((now - oldest).total_seconds())) if oldest else 0
    due = jobs["oldest_due_at"]
    overdue = max(0, int((now - due).total_seconds())) if due else 0
    return {
        "sessions_behind": int(backlog["sessions"]),
        "oldest_behind_received_at": oldest,
        "reports_current_until": oldest or now,
        "lag_seconds": lag,
        "queued_jobs": jobs["queued"],
        "running_jobs": jobs["running"],
        "overdue_seconds": overdue,
        "failed_jobs_in_period": jobs["failed_in_period"],
        "thresholds": {"overdue_seconds": BEHIND_JOBS_SECONDS},
        "behind": bool(_behind_reason(int(backlog["sessions"]), lag, overdue, jobs)),
    }


def _behind_reason(sessions_behind: int, lag: int, overdue: int, jobs: dict) -> str | None:
    if overdue >= BEHIND_JOBS_SECONDS:
        return f"Usage reports are more than {BEHIND_JOBS_SECONDS // 60} minutes behind their schedule"
    if sessions_behind and jobs["failed_in_period"]:
        return "Projection jobs failed in this period while sessions are still missing from the usage reports"
    if sessions_behind > jobs["queued"] + jobs["running"] and lag >= BEHIND_JOBS_SECONDS:
        if jobs["reprojecting"]:
            return "A full re-projection is re-reading sessions in the background, behind live projections"
        return "Sessions are missing from the usage reports and no projection job is queued to add them"
    return None


def _required_people(since: datetime) -> dict[str, Any]:
    from app.auth.group_sources import group_labels

    names = required_group_names()
    groups_by_name = {group["name"].casefold(): group for group in user_groups_repo().list_all()}
    groups: list[dict] = []
    members: dict[str, dict] = {}
    for name in names:
        group = groups_by_name.get(name.casefold())
        if group is None:
            groups.append({"name": name, "found": False, "members": 0})
            continue
        rows = [
            row
            for row in user_group_members_repo().list_members_for_group(group["id"])
            if row.get("active", True) and (row.get("kind") or HUMAN_KIND) == HUMAN_KIND
        ]
        groups.append(
            {"name": group["name"], "label": group_labels.group_label(group), "found": True, "members": len(rows)}
        )
        for row in rows:
            members.setdefault(row["id"], {"user_id": row["id"], "email": row["email"], "name": row.get("name")})
    last_seen = client_sessions_repo().last_telemetry_by_owner(list(members))
    never, quiet, sent = [], [], 0
    for user_id, member in members.items():
        last = last_seen.get(user_id)
        if last is None:
            never.append(member)
        elif last < since:
            quiet.append({**member, "last_telemetry_at": last})
        else:
            sent += 1
    quiet.sort(key=lambda row: row["last_telemetry_at"])
    return {
        "setting": "session_telemetry.required_for_groups",
        "configured": bool(names),
        "groups": groups,
        "people": len(members),
        "sent": sent,
        "never_sent": len(never),
        "quiet": len(quiet),
        "never_sent_people": sorted(never, key=lambda row: row["email"])[:LISTED_PEOPLE],
        "quiet_people": quiet[:LISTED_PEOPLE],
    }


def _rejected(since: datetime, until: datetime) -> dict[str, Any]:
    found = telemetry_health_repo().rejected_tokens(since, until, LISTED_TOKENS)
    tokens = access_token_repo()
    records = {row["token_id"]: tokens.get_by_id(row["token_id"]) for row in found["tokens"] if row["token_id"]}
    owner_ids = {row["user_id"] for row in found["tokens"] if row["user_id"]}
    owner_ids |= {record["user_id"] for record in records.values() if record and record.get("user_id")}
    emails = users_repo().get_by_ids(sorted(owner_ids))
    listed = []
    for row in found["tokens"]:
        record = records.get(row["token_id"]) if row["token_id"] else None
        owner_id = row["user_id"] or (record or {}).get("user_id") or None
        listed.append(
            {
                "token_id": row["token_id"] or None,
                "token_name": (record or {}).get("name"),
                "user_id": owner_id,
                "user_email": emails.get(owner_id) if owner_id else None,
                "reason": row["reason"],
                "reason_text": _reason_text(row["reason"], row["scheme"]),
                "scheme": row["scheme"] if row["reason"] == "malformed_header" else None,
                "user_agent": row["user_agent"] or None,
                "user_agents": int(row["user_agents"]),
                "requests": int(row["requests"]),
                "first_seen_at": row["first_minute"],
                "last_seen_at": row["last_minute"],
            }
        )
    return {
        "tokens": listed,
        "by_reason": [
            {**row, "reason_text": REASON_TEXT.get(row["reason"], row["reason"])} for row in found["by_reason"]
        ],
        "identified_requests": found["identified_requests"],
        "anonymous_requests": found["anonymous_requests"],
    }


def _reason_text(reason: str, scheme: str) -> str:
    if reason != "malformed_header":
        return REASON_TEXT.get(reason, reason)
    return SCHEME_TEXT.get(scheme) or f"The Authorization header uses {scheme} instead of a Bearer token"


def _coverage(period: Period) -> dict[str, Any]:
    sessions = client_sessions_repo()
    nobody = sessions.sessions_without_account(period.since, period.until, LISTED_IDENTITIES)
    mask_hints(nobody["identities"])
    add_suggestions(nobody["identities"])
    return {
        "required": _required_people(period.since),
        "senders": sessions.senders(period.since, period.until),
        "sessions_without_account": nobody,
        "rejected": _rejected(period.since, period.until),
    }


def _plural(count: int, one: str, many: str) -> str:
    return f"{count:,} {one if count == 1 else many}"


def _mebibytes(size: int) -> str:
    return f"{size / (1024 * 1024):,.0f} MiB"


def _waited(seconds: int) -> str:
    return f"{seconds // 60:,} min" if seconds >= 60 else f"{seconds} s"


def _inbox_backlog(inbox: dict[str, Any]) -> dict[str, Any] | None:
    waiting = int(inbox.get("pending_rows") or 0)
    size = int(inbox.get("pending_bytes") or 0)
    waited = int(inbox.get("oldest_pending_age_seconds") or 0)
    limit = inbox_limit_bytes()
    if not waiting or (size < INBOX_FILLING_SHARE * limit and waited < BEHIND_JOBS_SECONDS):
        return None
    at_the_cap = " At the cap the receiver refuses most requests." if store_first_enabled() else ""
    return {
        "count": waiting,
        "sentence": (
            f"{_plural(waiting, 'stored batch waits', 'stored batches wait')} to be processed, "
            f"{_mebibytes(size)} of the {_mebibytes(limit)} inbox, and the oldest was received "
            f"{_waited(waited)} ago.{at_the_cap}"
        ),
    }


def _unauthorized_sentence(count: int, by_reason: list[dict[str, Any]]) -> str:
    split: dict[str, int] = defaultdict(int)
    for row in by_reason:
        split[UNAUTHORIZED_PHRASES.get(row["reason"], TOKEN_REFUSED_PHRASE)] += int(row["requests"])
    parts = [f"{n:,} {phrase}" for phrase, n in sorted(split.items(), key=lambda item: (-item[1], item[0]))]
    unexplained = count - sum(split.values())
    if unexplained > 0:
        parts.append(f"{unexplained:,} without a recorded reason")
    sentence = f"{_plural(count, 'request was', 'requests were')} refused as unauthorized"
    return f"{sentence}: {', '.join(parts)}." if parts else f"{sentence}."


def _percent(part: int, whole: int) -> str:
    if not whole:
        return "0 %"
    share = 100 * part / whole
    return f"{share:.1f} %" if share < 10 else f"{share:.0f} %"


def verdict(
    period: Period,
    totals: dict[str, int],
    headroom: dict[str, Any],
    freshness: dict[str, Any],
    rejected: dict[str, Any],
    inbox: dict[str, Any],
    reprojecting: bool,
) -> dict[str, Any]:
    total = sum(totals.values())
    refused = sum(totals.get(name, 0) for name in REFUSED_OUTCOMES)
    processing = _processing_evidence(inbox["failed"])
    backlog = _inbox_backlog(inbox)
    unprocessed = sum(processing.values())
    unauthorized = max(totals.get("unauthorized", 0), sum(int(row["requests"]) for row in rejected["by_reason"]))
    hot = headroom["hot_minutes"]
    words = WINDOW_WORDS[period.window]
    evidence: list[dict[str, Any]] = [
        {"code": name, "count": totals[name], "text": OUTCOME_EVIDENCE[name]}
        for name in REFUSED_OUTCOMES
        if totals.get(name)
    ]
    evidence.extend(
        {"code": name, "count": processing[name], "text": text}
        for name, text in PROCESSING_EVIDENCE.items()
        if processing.get(name)
    )
    if backlog:
        evidence.append(
            {
                "code": "inbox_backlog",
                "count": backlog["count"],
                "text": "Stored batches the worker has not processed yet, so their events are not in the reports",
            }
        )
    if unauthorized:
        evidence.append(
            {
                "code": "unauthorized",
                "count": unauthorized,
                "text": "Requests refused because they carried no token the server accepts",
            }
        )
    if hot >= HOT_MINUTES:
        evidence.append(
            {
                "code": "hot_minutes",
                "count": hot,
                "text": (
                    f"Minutes with the slots at least {int(HOT_UTILISATION * 100)} % busy "
                    f"or a request waiting over {HOT_WAIT_MS / 1000:g} s for one"
                ),
            }
        )
    if freshness["behind"]:
        evidence.append(
            {
                "code": "reports_behind",
                "count": freshness["sessions_behind"],
                "text": _behind_reason(
                    freshness["sessions_behind"],
                    freshness["lag_seconds"],
                    freshness["overdue_seconds"],
                    {
                        "failed_in_period": freshness["failed_jobs_in_period"],
                        "queued": freshness["queued_jobs"],
                        "running": freshness["running_jobs"],
                        "reprojecting": reprojecting,
                    },
                ),
            }
        )
    if not total:
        evidence.append({"code": "no_requests", "count": 0, "text": "No requests were counted in this period"})
    if unprocessed or refused or unauthorized:
        state = "missing_events" if unprocessed else "refusing"
        sentences = [backlog["sentence"]] if backlog else []
        if unprocessed:
            sentences.append(
                f"{_plural(unprocessed, 'stored batch', 'stored batches')} could not be processed and "
                "wait in the inbox now, so their events are missing from the reports."
            )
        if refused:
            sentences.append(
                f"The receiver refused {_plural(refused, 'request', 'requests')} of {total:,} "
                f"({_percent(refused, total)}) in the last {words}."
            )
        if totals.get("inbox_full"):
            sentences.append(
                f"{_plural(totals['inbox_full'], 'request was', 'requests were')} refused because the inbox of "
                "waiting batches was full, so the worker is not keeping up."
            )
        if unauthorized:
            sentences.append(_unauthorized_sentence(unauthorized, rejected["by_reason"]))
        headline = " ".join(sentences)
        detail = ""
        if unprocessed:
            detail = "A failed batch is processed again after the next deploy and expires after seven days. "
        elif refused:
            detail = "Clients retry a refused request, so this is not the same as lost data. "
        if unauthorized:
            detail += (
                "A request refused as unauthorized is refused again on every retry until the client's "
                "token or header is fixed, so its events are lost. "
            )
        detail += "Missing events are not measured yet."
    elif hot >= HOT_MINUTES or freshness["behind"] or backlog:
        state = "near_limit"
        if backlog:
            headline = backlog["sentence"]
        elif hot >= HOT_MINUTES:
            headline = "The receiver is close to its limit."
        else:
            headline = "Reports are running behind."
        detail = "Nothing was refused in this period. Missing events are not measured yet."
    else:
        state = "ok"
        headline = f"Nothing refused in the last {words}."
        detail = "Missing events are not measured yet."
    return {"state": state, "loss_measured": False, "headline": headline, "detail": detail, "evidence": evidence}


def _processing_evidence(inbox_failed: dict[str, int]) -> dict[str, int]:
    undecodable = int(inbox_failed.get("undecodable", 0))
    return {
        "processing_failed": sum(int(count) for reason, count in inbox_failed.items() if reason != "undecodable"),
        "processing_undecodable": undecodable,
    }


def _utc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    if isinstance(value, dict):
        return {key: _utc(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_utc(item) for item in value]
    return value


def build_report(window: str = DEFAULT_WINDOW, now: datetime | None = None) -> dict[str, Any]:
    at = (now or datetime.now(UTC)).astimezone(UTC)
    period = period_for(window, at)
    repo = telemetry_health_repo()
    totals: dict[str, int] = defaultdict(int)
    by_signal: dict[str, int] = defaultdict(int)
    for row in repo.outcome_totals(period.since, period.until):
        totals[row["outcome"]] += int(row["requests"])
        by_signal[row["signal"]] += int(row["requests"])
    total = sum(totals.values())
    load_rows = repo.minute_load(min(period.since, period.until - WEEK), period.until)
    lock_rows = repo.lock_wait_minutes(period.since, period.until)
    headroom = _headroom(
        period, load_rows, repo.timing_totals(period.since, period.until), total, totals["busy"], lock_rows
    )
    minutes = headroom.pop("_minutes")
    series = _series(period, repo.outcome_series(period.since, period.until, STEP_SECONDS[window]), minutes, lock_rows)
    counting_since = repo.first_minute()
    jobs = repo.projection_jobs(period.since, period.until, at)
    freshness = _freshness(at, client_sessions_repo().projection_backlog(), jobs)
    coverage = _coverage(period)
    report = {
        "window": window,
        "generated_at": at,
        "period": {"since": period.since, "until": period.until, "minutes": period.minutes},
        "ledger": {
            "counting_since": counting_since,
            "covers_period": counting_since is not None and counting_since <= period.since,
            "flush_interval_seconds": int(FLUSH_INTERVAL_SECONDS),
            "retention_days": RETENTION_DAYS,
        },
        "verdict": verdict(
            period,
            totals,
            headroom,
            freshness,
            coverage["rejected"],
            otlp_inbox_repo().status(),
            jobs["reprojecting"],
        ),
        "requests": {
            "total": total,
            "refused": sum(totals[name] for name in REFUSED_OUTCOMES),
            "by_outcome": [
                {"outcome": name, "requests": totals[name], "share": round(totals[name] / total, 4)}
                for name in OUTCOMES
                if totals[name]
            ],
            "by_signal": [{"signal": name, "requests": count} for name, count in sorted(by_signal.items())],
        },
        "series": series,
        "headroom": headroom,
        "freshness": freshness,
        "coverage": coverage,
        "blind_spots": list(BLIND_SPOTS),
    }
    return _utc(report)
