from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator, Mapping
from datetime import UTC, datetime
from itertools import islice
from typing import Any

from src.issue_responders import active_rubric, live_targets, responds_to
from src.issue_triage import (
    CONNECTOR_MOVES,
    DEFAULT_RESPONDER_NAME,
    MOVE_FAILED,
    MOVE_REASSIGN,
    MOVE_TRIAGE,
    MOVE_UNSURE,
    REFUSED_NOT_TRIAGED,
    REFUSED_RELINK_PENDING,
    REFUSED_RESOLVED,
    REFUSED_RESTRICTED,
    REFUSED_TRACKER_UNAVAILABLE,
    REFUSED_WITHDRAW,
    REFUSED_WITHDRAW_PENDING,
    REASON_REPORTER_ALONE,
    REASON_RESPONDER_GONE,
    REASON_TRACKER_REFUSED,
    SUPPORT_MOVES,
    Responder,
    Rubric,
    default_responder,
    load_rubric,
    resolve_responder,
    triage_on,
)
from src.issue_duplicates import REFUSED_HAS_DUPLICATES
from src.models.issue_triage import DEFAULT_RESPONDER_ID

logger = logging.getLogger(__name__)

TRIAGE_MOVES = (MOVE_TRIAGE, MOVE_UNSURE, MOVE_FAILED)
TRIAGE_CONTEXT_KEYS = ("triage_responder", "passed_on_by", "passed_on_at", "reported_at")

KIND = "issue_responder"
REPLY_KIND = "issue_responder_reply"
TARGET_TYPE = "issue_report"
RESOLVED = "Resolved"
ANSWERED = "Answered"
MOVED_ON = "Assigned to another responder"
SWITCHED_OFF = "Responder queues are off"
AWAITING = "awaiting_customer"
ASSIGNEE_ATTEMPTS = 3
PEOPLE_MAX = 20


def event_key(issue_id: str, version: int) -> str:
    return f"{KIND}:{issue_id}:{version}"


def responder_ref(responder: Responder) -> dict[str, str]:
    return {"id": responder.id, "name": responder.name, "kind": responder.kind}


def tracker_refusal(row: Mapping[str, Any]) -> str | None:
    from app import support_config
    from src.issue_privacy import withheld_from_tracker

    if withheld_from_tracker(row):
        return REFUSED_RESTRICTED
    from src.repositories import issue_triage_repo

    released = issue_triage_repo().latest_release(str(row["id"]))
    if (
        released is not None
        and released["cause"] == "withdraw"
        and not (released["withdraw_answered_at"] or released["withdraw_error"])
    ):
        return REFUSED_WITHDRAW_PENDING
    cutover = support_config.cutover_at()
    if not support_config.outbound_can_reach_tracker() or cutover is None or row["created_at"] < cutover:
        return REFUSED_TRACKER_UNAVAILABLE
    return None


def sees_report(responder: Responder, row: Mapping[str, Any]) -> bool:
    from src.issue_privacy import issue_right

    right = issue_right(row)
    if right is None or responder.kind != "group" or responder.id == DEFAULT_RESPONDER_ID:
        return True
    return next(_holders(responder.group_id, row), None) is not None


def _holding(members: Iterable[Mapping[str, Any]], row: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    from src.issue_participants import may_see
    from src.service_accounts import is_person

    for member in members:
        if member.get("active") is not False and is_person(member) and may_see(row, str(member["id"])):
            yield member


def _holders(group_id: str | None, row: Mapping[str, Any]) -> Iterator[str]:
    if not group_id:
        return
    from src.repositories import user_group_members_repo

    for member in _holding(user_group_members_repo().list_members_for_group(group_id), row):
        yield str(member["id"])


def _reporter(row: Mapping[str, Any]) -> str | None:
    return str(row["created_by"]) if row.get("created_by") and row.get("created_by_email") else None


def _skipped_reporter(responder: Responder, holders: list[str], row: Mapping[str, Any]) -> str | None:
    reporter = _reporter(row)
    if reporter in holders and (len(holders) > 1 or responder.id == DEFAULT_RESPONDER_ID):
        return reporter
    return None


def responder_people(
    responder: Responder, row: Mapping[str, Any], members: Iterable[Mapping[str, Any]]
) -> tuple[list[dict[str, str]], bool]:
    holding = list(_holding(members, row))
    skipped = _skipped_reporter(responder, [str(m["id"]) for m in holding], row)
    people = sorted(
        (
            {"name": str(m.get("name") or "").strip() or str(m["email"]), "email": str(m["email"])}
            for m in holding
            if str(m["id"]) != skipped
        ),
        key=lambda person: (person["name"].casefold(), person["email"]),
    )
    return people[:PEOPLE_MAX], len(people) > PEOPLE_MAX


def past_reporter(rubric: Rubric, responder: Responder, row: Mapping[str, Any]) -> Responder | None:
    reporter = _reporter(row)
    if reporter is None or responder.kind != "group" or responder.id == DEFAULT_RESPONDER_ID:
        return None
    alone = list(islice(_holders(responder.group_id, row), 2)) == [reporter]
    return default_responder(rubric) if alone else None


def answer_redirect(
    rubric: Rubric, responder_id: str, responder_kind: str, row: Mapping[str, Any]
) -> tuple[Responder, str] | None:
    if responder_kind == "group" and responder_id == DEFAULT_RESPONDER_ID:
        return None
    responder = resolve_responder(rubric, responder_id)
    if "support_tracker" in (responder_kind, responder.kind):
        return (default_responder(rubric), REASON_TRACKER_REFUSED) if tracker_refusal(row) is not None else None
    if responder.id != responder_id:
        return responder, REASON_RESPONDER_GONE
    alone = past_reporter(rubric, responder, row)
    return None if alone is None else (alone, REASON_REPORTER_ALONE)


def reassign_choices(
    rubric: Rubric,
    row: Mapping[str, Any],
    current_id: str | None,
    *,
    current_kind: str | None,
    retry_tracker: bool = False,
) -> list[Responder]:
    tracker_ok = tracker_refusal(row) is None
    return [
        r
        for r in live_targets(rubric)
        if ((r.id, r.kind) != (current_id, current_kind) or (retry_tracker and r.kind == "support_tracker"))
        and (r.kind != "support_tracker" or tracker_ok)
        and sees_report(r, row)
    ]


def _withdrawal_view(withdrawal: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if withdrawal is None:
        return None
    if withdrawal.get("withdraw_answered_at") is not None:
        state = "answered"
    elif withdrawal.get("withdraw_error"):
        state = "refused"
    else:
        state = "sending"
    return {
        "key": withdrawal["external_key"],
        "state": state,
        "outcome": withdrawal.get("withdraw_outcome"),
        "error": withdrawal.get("withdraw_error"),
        "released_at": withdrawal["released_at"],
        "answered_at": withdrawal.get("withdraw_answered_at"),
    }


def _relink_view(relink: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if relink is None:
        return None
    if relink.get("answered_at") is not None:
        state = "answered"
    elif relink.get("error"):
        state = "refused"
    else:
        state = "sending"
    return {
        "from_key": relink["from_key"],
        "state": state,
        "answered_key": relink.get("answered_key"),
        "error": relink.get("error"),
        "relinked_at": relink["relinked_at"],
        "answered_at": relink.get("answered_at"),
    }


def responder_name(rubric: Rubric, responder_id: str) -> str:
    if responder_id == DEFAULT_RESPONDER_ID:
        return DEFAULT_RESPONDER_NAME
    named = rubric.responder(responder_id)
    return named.name if named else responder_id


def _name_of(rubric: Rubric, responder_id: str | None) -> str | None:
    return None if responder_id is None else responder_name(rubric, responder_id)


def _utc(value: datetime) -> str:
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _person_name(user_id: str) -> str | None:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    user = users_repo().get_by_id(user_id)
    return usable_name((user or {}).get("name")) if is_person(user) else None


def triage_context(row: Mapping[str, Any]) -> dict[str, str]:
    from src.repositories import RequiresPostgresBackend, issue_triage_repo

    try:
        moves = issue_triage_repo().list_moves(str(row["id"]))
    except RequiresPostgresBackend:
        return {}
    if not moves or not triage_on():
        return {}
    rubric = load_rubric()
    out: dict[str, str] = {}
    first = next((m for m in moves if m["move"] in TRIAGE_MOVES), None)
    picked = _name_of(rubric, first["to_responder_id"]) if first else None
    if picked:
        out["triage_responder"] = picked
    last = moves[-1]
    if last["move"] == MOVE_REASSIGN and last["to_responder_kind"] == "support_tracker" and last.get("actor_id"):
        by = _person_name(str(last["actor_id"]))
        if by:
            out["passed_on_by"] = by
            out["passed_on_at"] = _utc(last["created_at"])
            out["reported_at"] = _utc(row["created_at"])
    return out


def usable_name(name: Any) -> str | None:
    named = str(name or "").strip()
    return named if named and "@" not in named else None


def accounts(user_ids: Iterable[Any]) -> dict[str, dict[str, Any]]:
    ids = sorted({str(uid) for uid in user_ids if uid})
    if not ids:
        return {}
    from src.repositories import users_repo

    return users_repo().get_info_by_ids(ids)


def _actor(move: Mapping[str, Any], known: Mapping[str, Mapping[str, Any]]) -> dict[str, str | None]:
    if move.get("actor_id"):
        person = known.get(str(move["actor_id"])) or {}
        email = person.get("email") or None
        actor = usable_name(person.get("name")) or email
        return {"actor": actor, "actor_email": email, "actor_source": "agnes" if actor else None}
    if move.get("actor_name"):
        source = "issue_connector" if move["move"] in CONNECTOR_MOVES else "support_tracker"
        return {"actor": move["actor_name"], "actor_email": None, "actor_source": source}
    return {"actor": None, "actor_email": None, "actor_source": None}


def _move_view(rubric: Rubric, move: Mapping[str, Any], actors: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "move": move["move"],
        "from_name": _name_of(rubric, move.get("from_responder_id")),
        "to_name": _name_of(rubric, move["to_responder_id"]),
        "to_kind": move["to_responder_kind"],
        "confidence": move.get("confidence"),
        "reason": move.get("reason"),
        **_actor(move, actors),
        "from_support": move["move"] in SUPPORT_MOVES,
        "related_number": move.get("related_number"),
        "created_at": move["created_at"],
    }


def history_moves(rubric: Rubric, moves: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    actors = accounts(m.get("actor_id") for m in moves)
    return [
        {
            **_move_view(rubric, m, actors),
            "id": m["id"],
            "report_id": m["issue_id"],
            "number": m["number"],
            "title": m["title"],
            "from_id": m.get("from_responder_id"),
            "to_id": m["to_responder_id"],
        }
        for m in moves
    ]


def _duplicate_refusal(
    repo: Any,
    row: Mapping[str, Any],
    triage: Mapping[str, Any],
    relink: Mapping[str, Any] | None,
) -> str | None:
    if triage.get("state") == "waiting":
        return REFUSED_NOT_TRIAGED
    if row.get("status") == "resolved":
        return REFUSED_RESOLVED
    if repo.has_duplicates(str(row["id"])):
        return REFUSED_HAS_DUPLICATES
    if relink is not None and relink["state"] == "sending":
        return REFUSED_RELINK_PENDING
    key = row.get("external_key")
    if key and triage.get("responder_kind") != "support_tracker" and not repo.key_released(str(row["id"]), str(key)):
        return REFUSED_WITHDRAW
    return None


def staff_view(row: Mapping[str, Any], user: Any, *, is_admin: bool) -> dict[str, Any] | None:
    rubric = active_rubric()
    if rubric is None:
        return None
    from src.repositories import issue_triage_repo

    repo = issue_triage_repo()
    triage = repo.get(str(row["id"]))
    if triage is None or not (is_admin or responds_to(user, triage, rubric)):
        return None
    moves = repo.list_moves(str(row["id"]))
    actors = accounts(m.get("actor_id") for m in moves)
    responder = resolve_responder(rubric, triage["responder_id"]) if triage.get("responder_id") else None
    withdrawal = repo.withdrawal(str(row["id"]))
    withdraws = (
        bool(row.get("external_key")) and triage.get("responder_kind") == "support_tracker" and withdrawal is None
    )
    relink = _relink_view(repo.relink(str(row["id"])))
    refused = relink is not None and relink["state"] == "refused"
    refusal = _duplicate_refusal(repo, row, triage, relink)
    reassign_to = reassign_choices(
        rubric, row, triage.get("responder_id"), current_kind=triage.get("responder_kind"), retry_tracker=refused
    )
    relinks = any(r.kind == "support_tracker" for r in reassign_to) and (
        refused or repo.latest_release(str(row["id"])) is not None
    )
    return {
        "marks_duplicate": refusal is None,
        "duplicate_refusal": refusal,
        "state": triage["state"],
        "version": int(triage["version"]),
        "responder": responder_ref(responder) if responder else None,
        "moves": [_move_view(rubric, m, actors) for m in moves],
        "reassign_to": [responder_ref(r) for r in reassign_to],
        "withdraws": withdraws,
        "withdrawal": _withdrawal_view(withdrawal),
        "relinks": relinks,
        "relink": relink,
    }


def holding_responders(issue_ids: list[str]) -> dict[str, dict[str, str]]:
    rubric = active_rubric() if issue_ids else None
    if rubric is None:
        return {}
    from src.repositories import issue_triage_repo
    from src.repositories.issue_reports_pg import WAITING_TEAM

    held = issue_triage_repo().responders_of(issue_ids, waiting=WAITING_TEAM)
    refs = {
        rid: {"id": rid, "name": "Waiting for triage", "kind": "waiting"}
        if rid == WAITING_TEAM
        else responder_ref(resolve_responder(rubric, rid))
        for rid in set(held.values())
    }
    return {i: refs[rid] for i, rid in held.items()}


def _members_who_see(responder: Responder, row: Mapping[str, Any]) -> list[str]:
    from app.notifications import admin_recipients

    holders = list(_holders(responder.group_id, row))
    skipped = {str(r["id"]) for r in admin_recipients()}
    reporter = _skipped_reporter(responder, holders, row)
    if reporter is not None:
        skipped.add(reporter)
    return [member_id for member_id in holders if member_id not in skipped]


def _payload(row: Mapping[str, Any], kind: str, key: str, title: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "event_key": key,
        "title": title[:200],
        "body": "Reply to it, resolve it, or reassign it.",
        "url": f"/me/issues?scope=assigned&report={row['id']}",
        "target_type": TARGET_TYPE,
        "target_id": str(row["id"]),
    }


def close_items(issue_id: str, resolution: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications(KIND, TARGET_TYPE, issue_id, resolution)
    _settle_reply_items(issue_id, resolution, None)


def _needs_reply(state: Mapping[str, Any] | None) -> bool:
    if (
        state is None
        or state["status"] == "resolved"
        or state["answer_held"]
        or state["last_word"] not in ("reporter", "participant")
    ):
        return False
    if state["status"] != AWAITING:
        return True
    replied, awaited = state["replied_at"], state["awaited_at"]
    return replied is not None and awaited is not None and replied > awaited


def _settle_reply_items(issue_id: str, resolution: str, by_user_id: str | None) -> None:
    try:
        from src.repositories import issue_reports_repo, notifications_inbox_repo

        with issue_reports_repo().locked_reply_state(issue_id) as (conn, state):
            if not _needs_reply(state):
                notifications_inbox_repo().resolve_target_on(
                    conn, REPLY_KIND, TARGET_TYPE, issue_id, resolution, by_user_id=by_user_id
                )
    except Exception:
        logger.warning("issue %s: could not close its reply items", issue_id, exc_info=True)


def close_reply_items(issue_id: str, by_user_id: str | None) -> None:
    _settle_reply_items(issue_id, ANSWERED, by_user_id)


def _assignee_of(issue_id: str) -> tuple[str | None, str | None]:
    from src.repositories import issue_triage_repo

    triage = issue_triage_repo().get(issue_id)
    return (None, None) if triage is None else (triage.get("responder_id"), triage.get("responder_kind"))


def _locked_assignee(state: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    return (None, None) if state is None else (state["responder_id"], state["responder_kind"])


def _holders_of(rubric: Rubric | None, assignee: tuple[str | None, str | None], row: Mapping[str, Any]) -> list[str]:
    responder_id, kind = assignee
    if rubric is None or responder_id is None or kind != "group":
        return []
    return _members_who_see(resolve_responder(rubric, responder_id), row)


def _hand_over_reply_items(row: Mapping[str, Any]) -> None:
    from src.repositories import issue_reports_repo, notifications_inbox_repo

    issue_id = str(row["id"])
    try:
        rubric = active_rubric()
        for _attempt in range(ASSIGNEE_ATTEMPTS):
            assignee = _assignee_of(issue_id)
            keep = _holders_of(rubric, assignee, row)
            with issue_reports_repo().locked_reply_state(issue_id) as (conn, state):
                if _locked_assignee(state) != assignee:
                    continue
                notifications_inbox_repo().resolve_target_on(
                    conn, REPLY_KIND, TARGET_TYPE, issue_id, MOVED_ON, keep_user_ids=keep
                )
            return
    except Exception:
        logger.warning("issue %s: could not hand its reply items over", issue_id, exc_info=True)


def announce_reply(row: Mapping[str, Any], author_id: str | None) -> None:
    try:
        rubric = active_rubric()
        if rubric is None:
            return
        from app.notifications import inbox_envelope, publish_notification
        from src.repositories import issue_reports_repo, notifications_inbox_repo

        issue_id = str(row["id"])
        payload = _payload(row, REPLY_KIND, f"{REPLY_KIND}:{issue_id}", f"Report #{row['number']} has a new reply")
        envelope = inbox_envelope(payload)
        if envelope is None:
            return
        inbox = notifications_inbox_repo()
        for _attempt in range(ASSIGNEE_ATTEMPTS):
            assignee = _assignee_of(issue_id)
            members = [m for m in _holders_of(rubric, assignee, row) if m != author_id]
            with issue_reports_repo().locked_reply_state(issue_id) as (conn, state):
                if not _needs_reply(state):
                    return
                if _locked_assignee(state) != assignee:
                    continue
                pairs = inbox.open_target_pairs_on(conn, REPLY_KIND, TARGET_TYPE, target_id=issue_id)
                waiting = {user for user, _ in pairs}
                fresh = [m for m in members if m not in waiting]
                written = inbox.upsert_rolling_many_on(conn, user_ids=fresh, **envelope) if fresh else []
            for member_id in written:
                publish_notification(member_id, {**payload, **envelope}, inbox=False)
            return
    except Exception:
        logger.warning("issue %s: could not tell its responder group about a reply", row.get("id"), exc_info=True)


def reconcile_items() -> None:
    from app.notifications import resolve_target_notifications

    rubric = active_rubric()
    if rubric is None:
        resolve_target_notifications(REPLY_KIND, TARGET_TYPE, None, SWITCHED_OFF)
        resolve_target_notifications(KIND, TARGET_TYPE, None, SWITCHED_OFF)
        return
    from src.repositories import issue_triage_repo

    issue_triage_repo().reopen_items_closed_while_off(kind=KIND, resolution=SWITCHED_OFF)


def _current_key(issue_id: str, state: Mapping[str, Any] | None) -> str | None:
    return None if state is None or state["version"] is None else event_key(issue_id, int(state["version"]))


def _settle_assignment_items(row: Mapping[str, Any], responder: Responder, payload: dict[str, Any]) -> list[str]:
    from app.notifications import inbox_envelope
    from src.repositories import RequiresPostgresBackend, issue_reports_repo, notifications_inbox_repo

    issue_id = str(row["id"])
    try:
        try:
            inbox = notifications_inbox_repo()
        except RequiresPostgresBackend:
            return []
        envelope = inbox_envelope(payload)
        announced = responder.kind == "group" and envelope is not None and active_rubric() is not None
        members = _members_who_see(responder, row) if announced else []
        with issue_reports_repo().locked_reply_state(issue_id) as (conn, state):
            current = _current_key(issue_id, state)
            inbox.resolve_target_on(conn, KIND, TARGET_TYPE, issue_id, MOVED_ON, except_event_key=current)
            if envelope is None or current != payload["event_key"] or state is None or state["status"] == "resolved":
                return []
            return [member_id for member_id in members if inbox.add_on(conn, user_id=member_id, **envelope)]
    except Exception:
        logger.warning("issue %s: could not tell its responder group it was assigned", issue_id, exc_info=True)
        return []


def announce_assignment(row: Mapping[str, Any], responder: Responder, version: int) -> None:
    title = f"Report #{row['number']} is assigned to {responder.name}"
    payload = _payload(row, KIND, event_key(str(row["id"]), version), title)
    written = _settle_assignment_items(row, responder, payload)
    _hand_over_reply_items(row)
    if not written:
        return
    from app.notifications import publish_notification

    for member_id in written:
        publish_notification(member_id, payload, inbox=False)
