from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from src.brain_pages.load import EVIDENCE_LIMIT, HIDDEN_EVIDENCE, People, org_reader
from src.corporate_memory.agreement import AGREEMENT_KEY

SWITCH = "brain_learned_page"
PAGE_PATH = "/brain/learned"
WEEK = timedelta(days=7)
FORTNIGHT = timedelta(days=14)
QUESTIONS_SHOWN = 10
SHARED_PEOPLE = 2
GROWTH_LIMIT = 6
QUESTION = "question"
CONTRADICTION = "contradiction"
DAYS = (7, 30, 90)
SOURCE_LIMIT = 500
CONFLICT_LIMIT = 200
HISTORY_BATCHES = 10
LEARNED = "learned"
CHANGED = "changed"
REMOVED = "removed"
REFUSED = "refused"
SETTLED = "settled"
ITEM_ACTIVE = "active"
STATUS_REJECTED = "rejected"
STATUS_APPLIED = "applied"
RESOLVE_CONFLICT = "resolve_conflict"


def enabled() -> bool:
    from app.switches import switch_value
    from src.brain_pages.sync import enabled as pages_enabled

    return bool(switch_value(SWITCH)) and pages_enabled()


def settle_path(request_id: str) -> str:
    return f"/decisions/requests/{quote(request_id, safe='')}/decide"


@dataclass
class Viewer:
    user: dict
    audience: Any
    curated: set[str] | None
    reads_transcripts: bool
    caller: Any
    people: People = field(default_factory=People)

    @property
    def admin(self) -> bool:
        return self.curated is None

    @property
    def email(self) -> str:
        return str(self.user.get("email") or "")


def _viewer(user: dict) -> Viewer:
    from app.auth.super_admin import can_read_transcripts
    from src.company_decisions.requests import caller_for
    from src.corporate_memory.curation import curated_domain_ids
    from src.corporate_memory.delivery import audience_for

    curated = curated_domain_ids(user)
    return Viewer(
        user=user,
        audience=replace(audience_for(user), dismissed=frozenset()),
        curated=curated,
        reads_transcripts=curated is None and can_read_transcripts(str(user["id"])),
        caller=caller_for(user, person_credential=True, via="web"),
    )


def _readable(viewer: Viewer, rows: Sequence[Mapping[str, Any]]) -> bool:
    from src.corporate_memory.delivery import admits, sharepoint_readable

    shown = [{**row, "status": ITEM_ACTIVE} for row in rows]
    if not all(admits(viewer.audience, row) for row in shown):
        return False
    return len(sharepoint_readable(viewer.audience, shown)) == len(shown)


def _item_visible(viewer: Viewer, item: Mapping[str, Any] | None, revision: Mapping[str, Any] | None = None) -> bool:
    if item is None:
        return False
    if item.get("private_source_at") is not None and not viewer.admin:
        return False
    rows: list[Mapping[str, Any]] = [item]
    if revision is not None:
        rows.append(
            {
                "id": item["id"],
                "revision": revision["revision"],
                "scope": revision.get("scope"),
                "domain_ids": list(revision.get("domain_ids") or []),
            }
        )
    return _readable(viewer, rows)


def _row_readable(viewer: Viewer, key: str, scope: Any, domain_ids: Any, proposal_id: Any) -> bool:
    from src.corporate_memory.delivery import admits
    from src.corporate_memory.proposal_dependencies import readable_candidates
    from src.corporate_memory.scope import ALL

    row = {"id": key, "status": ITEM_ACTIVE, "scope": str(scope or ALL), "domain_ids": list(domain_ids or [])}
    if not admits(viewer.audience, row):
        return False
    if not proposal_id:
        return True
    return bool(readable_candidates(viewer.audience.scope, [{**row, "proposal_id": str(proposal_id)}]))


def _proposal_readable(viewer: Viewer, proposal: Mapping[str, Any] | None) -> bool:
    if proposal is None:
        return False
    payload = proposal.get("payload") or {}
    return _row_readable(
        viewer, f"proposal:{proposal['id']}", payload.get("scope"), payload.get("domain_ids"), proposal["id"]
    )


def _before_readable(viewer: Viewer, row: Mapping[str, Any]) -> bool:
    return _row_readable(
        viewer,
        f"before:{row['id']}",
        row.get("previous_scope"),
        row.get("previous_domain_ids"),
        row.get("previous_proposal_id"),
    )


def _may_retire(viewer: Viewer, item: Mapping[str, Any]) -> bool:
    if item.get("status") != ITEM_ACTIVE:
        return False
    domains = {str(d) for d in item.get("domain_ids") or []}
    return viewer.curated is None or (bool(domains) and domains <= viewer.curated)


def _decider(viewer: Viewer, actor: Any) -> str | None:
    from app.instance_config import get_instance_brand_short
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR

    if not actor:
        return None
    if str(actor) == AUTOPILOT_ACTOR:
        return get_instance_brand_short()
    person = viewer.people.get(actor)
    return str(person.get("name") or person.get("email") or "").strip() or None


def _sources(viewer: Viewer, proposal_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    from app.api.memory_review import chat_access
    from src.corporate_memory.evidence_links import chat_thread_ids, chats_by_id, conversation_url
    from src.corporate_memory.review import hidden_proposal_ids
    from src.repositories import improvement_proposals_repo

    wanted = list(dict.fromkeys(p for p in proposal_ids if p))
    held = hidden_proposal_ids(wanted, str(viewer.user["id"])) if wanted else set()
    wanted = [p for p in wanted if p not in held]
    if not wanted:
        return {}
    rows = improvement_proposals_repo().evidence_for_proposals(wanted, limit=EVIDENCE_LIMIT, reader=org_reader())
    kept = [r for r in rows if r.get("withdrawn_at") is None and r.get("evidence_kind") not in HIDDEN_EVIDENCE]
    chats = chats_by_id(chat_thread_ids(kept), chat_access)
    found: dict[str, list[dict[str, Any]]] = {}
    seen: set[tuple[str, str]] = set()
    for row in kept:
        proposal_id = str(row["proposal_id"])
        person = str(row.get("user_id") or "")
        url = conversation_url(
            row, viewer_email=viewer.email, viewer_reads_transcripts=viewer.reads_transcripts, chats=chats
        )
        key = (proposal_id, person or str(row.get("thread_id") or ""))
        if key in seen:
            continue
        seen.add(key)
        name = str(viewer.people.get(person).get("name") or "").strip() if person else ""
        if not name and not url:
            continue
        found.setdefault(proposal_id, []).append({"name": name or None, "conversation_url": url})
    return found


def _proposals(ids: Iterable[str]) -> dict[str, dict]:
    from src.repositories import improvement_proposals_repo

    wanted = list(dict.fromkeys(i for i in ids if i))
    if not wanted:
        return {}
    return {str(p["id"]): p for p in improvement_proposals_repo().by_ids(wanted, reader=org_reader())}


def _event(
    kind: str,
    *,
    event_id: str,
    at: Any,
    fact: str,
    item_id: str | None,
    reason: Any = None,
    decided_by: str | None = None,
    sources: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": event_id,
        "kind": kind,
        "at": at,
        "fact": " ".join(str(fact or "").split()),
        "item_id": item_id,
        "reason": (str(reason).strip() or None) if reason else None,
        "decided_by": decided_by,
        "sources": sources or [],
        "page": None,
        "can_undo": False,
        "before": None,
        "revision": None,
    }


def _scan(
    fetch: Callable[[datetime | None], list[dict]],
    keep: Callable[[list[dict]], list[dict]],
    stamp: Callable[[Mapping[str, Any]], Any],
) -> tuple[list[dict], bool]:
    shown: list[dict] = []
    seen: set[str] = set()
    until: datetime | None = None
    for _ in range(HISTORY_BATCHES):
        batch = fetch(until)
        rows = [r for r in batch if str(r["id"]) not in seen]
        if not rows:
            return shown, len(batch) >= SOURCE_LIMIT
        seen |= {str(r["id"]) for r in rows}
        for row in keep(rows):
            shown.append(row)
            if len(shown) >= SOURCE_LIMIT:
                return shown, True
        if len(batch) < SOURCE_LIMIT:
            return shown, False
        until = min(_stamp(stamp(r)) for r in rows)
    return shown, True


def _visible_revisions(viewer: Viewer, since: datetime) -> tuple[list[dict], dict[str, dict], bool]:
    from src.repositories import memory_items_repo

    repo = memory_items_repo()
    current: dict[str, dict] = {}

    def keep(rows: list[dict]) -> list[dict]:
        current.update(repo.current_many([str(r["item_id"]) for r in rows], reader=org_reader()))
        kept = []
        for row in rows:
            item = current.get(str(row["item_id"]))
            if item is None:
                continue
            if not _item_visible(viewer, {**item, "private_source_at": row.get("private_source_at")}, row):
                continue
            if int(row["revision"]) > 1 and " ".join(str(row.get("previous_statement") or "").split()) == " ".join(
                str(row.get("statement") or "").split()
            ):
                continue
            kept.append(row)
        return kept

    shown, cut = _scan(
        lambda until: repo.revisions_since(since, limit=SOURCE_LIMIT, reader=org_reader(), until=until),
        keep,
        lambda row: row["created_at"],
    )
    return shown, current, cut


def _revision_events(viewer: Viewer, since: datetime) -> tuple[list[dict], dict[str, dict], bool]:
    from src.corporate_memory.review import hidden_proposal_ids

    shown, current, cut = _visible_revisions(viewer, since)
    proposals = _proposals(str(r["proposal_id"]) for r in shown if r.get("proposal_id"))
    held = hidden_proposal_ids(list(proposals), str(viewer.user["id"])) if proposals else set()
    sources = _sources(viewer, (str(r["proposal_id"]) for r in shown if r.get("proposal_id")))
    events = []
    for row in shown:
        item = current[str(row["item_id"])]
        proposal = proposals.get(str(row.get("proposal_id") or ""))
        from_people = sources.get(str(row.get("proposal_id") or ""), [])
        if not from_people and row.get("created_by"):
            name = _decider(viewer, row["created_by"])
            if name:
                from_people = [{"name": name, "conversation_url": None}]
        event = _event(
            LEARNED if int(row["revision"]) == 1 else CHANGED,
            event_id=f"rev:{row['id']}",
            at=row["created_at"],
            fact=row.get("statement") or row.get("title") or "",
            item_id=str(row["item_id"]),
            reason=None if str(row.get("proposal_id") or "") in held else (proposal or {}).get("decision_note"),
            decided_by=_decider(viewer, (proposal or {}).get("decided_by")),
            sources=from_people,
        )
        event["can_undo"] = int(item.get("revision") or 0) == int(row["revision"]) and _may_retire(viewer, item)
        event["revision"] = int(row["revision"])
        if int(row["revision"]) > 1 and _before_readable(viewer, row):
            event["before"] = " ".join(str(row.get("previous_statement") or "").split()) or None
        events.append(event)
    return events, current, cut


def _removed_events(viewer: Viewer, since: datetime) -> tuple[list[dict], bool]:
    from src.repositories import memory_items_repo

    repo = memory_items_repo()
    shown, cut = _scan(
        lambda until: repo.retired_since(since, limit=SOURCE_LIMIT, reader=org_reader(), until=until),
        lambda rows: [row for row in rows if _item_visible(viewer, row)],
        lambda row: row["retired_at"],
    )
    found = _proposals(str(r["retired_by_proposal_id"]) for r in shown if r.get("retired_by_proposal_id"))
    proposals = {key: p for key, p in found.items() if _proposal_readable(viewer, p)}
    sources = _sources(viewer, proposals)
    events = []
    for row in shown:
        proposal = proposals.get(str(row.get("retired_by_proposal_id") or ""))
        decider = (found.get(str(row.get("retired_by_proposal_id") or "")) or {}).get("decided_by") or row.get(
            "retired_by"
        )
        events.append(
            _event(
                REMOVED,
                event_id=f"retired:{row['id']}",
                at=row["retired_at"],
                fact=row.get("statement") or row.get("title") or "",
                item_id=str(row["id"]),
                reason=(proposal or {}).get("decision_note") or row.get("retired_note"),
                decided_by=_decider(viewer, decider),
                sources=sources.get(str(row.get("retired_by_proposal_id") or ""), []),
            )
        )
    return events, cut


def _refused_events(viewer: Viewer, since: datetime) -> tuple[list[dict], bool]:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR
    from src.corporate_memory.review import persona_hidden
    from src.repositories import improvement_proposals_repo

    if not viewer.admin:
        return [], False
    rows = [
        row
        for row in improvement_proposals_repo().decided_since(
            since, status=STATUS_REJECTED, limit=SOURCE_LIMIT, reader=org_reader()
        )
        if not persona_hidden(row, str(viewer.user["id"]))
    ]
    sources = _sources(viewer, (str(r["id"]) for r in rows))
    events = []
    for row in rows:
        if row.get("action") == RESOLVE_CONFLICT and (row.get("decided_by") != AUTOPILOT_ACTOR or _lost_agreement(row)):
            continue
        payload = row.get("payload") or {}
        events.append(
            _event(
                REFUSED,
                event_id=f"refused:{row['id']}",
                at=row["decided_at"],
                fact=payload.get("statement") or row.get("subject") or "",
                item_id=str(row["target_id"]) if row.get("target_id") else None,
                reason=row.get("decision_note"),
                decided_by=_decider(viewer, row.get("decided_by")),
                sources=sources.get(str(row["id"]), []),
            )
        )
    return events, len(rows) >= SOURCE_LIMIT


def _conflict_items(rows: Sequence[dict]) -> tuple[dict[str, dict], dict[str, dict]]:
    from src.repositories import memory_items_repo

    proposals = _proposals(str(r.get("origin_ref") or "") for r in rows)
    targets = [str(p["target_id"]) for p in proposals.values() if p.get("target_id")]
    if not targets:
        return proposals, {}
    repo = memory_items_repo()
    private = repo.private_source_ids(targets, reader=org_reader())
    items = {
        key: {**item, "private_source_at": True if key in private else None}
        for key, item in repo.current_many(targets, reader=org_reader()).items()
    }
    return proposals, items


def _conflict_item(row: Mapping[str, Any], proposals: dict[str, dict], items: dict[str, dict]) -> dict | None:
    proposal = proposals.get(str(row.get("origin_ref") or ""))
    if proposal is None or not proposal.get("target_id"):
        return None
    return items.get(str(proposal["target_id"]))


def _conflict_visible(
    viewer: Viewer, row: Mapping[str, Any], item: Mapping[str, Any] | None, proposals: dict[str, dict]
) -> bool:
    from src.company_decisions.requests import can_see

    if not _item_visible(viewer, item):
        return False
    if can_see(viewer.caller, dict(row)):
        return True
    return _proposal_readable(viewer, proposals.get(str(row.get("origin_ref") or "")))


def _evidence_reach(proposal_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    from src.repositories import improvement_proposals_repo

    wanted = list(dict.fromkeys(p for p in proposal_ids if p))
    if not wanted:
        return {}
    rows = improvement_proposals_repo().evidence_for_proposals(wanted, limit=EVIDENCE_LIMIT, reader=org_reader())
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.get("withdrawn_at") is not None or row.get("evidence_kind") in HIDDEN_EVIDENCE:
            continue
        entry = found.setdefault(str(row["proposal_id"]), {"people": set(), "threads": set(), "last": None})
        if row.get("user_id"):
            entry["people"].add(str(row["user_id"]))
        if row.get("thread_id"):
            entry["threads"].add((str(row.get("source") or ""), str(row["thread_id"])))
        seen = row.get("conversation_end") or row.get("created_at")
        if seen is not None and (entry["last"] is None or _stamp(seen) > _stamp(entry["last"])):
            entry["last"] = seen
    return found


def _names(viewer: Viewer, user_ids: Iterable[str]) -> list[str]:
    names = [str(viewer.people.get(u).get("name") or "").strip() for u in sorted(user_ids)]
    return [n for n in names if n]


def _open_conflicts(viewer: Viewer, week_start: datetime) -> list[dict]:
    from src.company_decisions.requests import can_decide
    from src.repositories import decision_requests_repo, memory_item_usage_repo, memory_items_repo
    from src.repositories.decision_requests_pg import OPEN
    from src.repositories.memory_item_usage_pg import DELIVERED, RETRIEVED

    rows = decision_requests_repo().memory_conflicts(statuses=[OPEN], since=None, limit=CONFLICT_LIMIT)
    proposals, items = _conflict_items(rows)
    shown = [r for r in rows if _conflict_visible(viewer, r, _conflict_item(r, proposals, items), proposals)]
    reach = _evidence_reach(str(r.get("origin_ref") or "") for r in shown)
    item_ids = [str(i["id"]) for i in (_conflict_item(r, proposals, items) for r in shown) if i]
    teachers = memory_items_repo().teachers(item_ids, reader=org_reader()) if item_ids else {}
    used = (
        memory_item_usage_repo().recent_use_counts(
            item_ids, since=week_start, kinds=(DELIVERED, RETRIEVED), reader=org_reader()
        )
        if item_ids
        else {}
    )
    found = []
    for row in shown:
        item = _conflict_item(row, proposals, items)
        proposal = proposals.get(str(row.get("origin_ref") or "")) or {}
        evidence = reach.get(str(proposal.get("id") or ""), {"people": set(), "threads": set(), "last": None})
        old_side = set(teachers.get(str(item["id"]), frozenset())) if item else set()
        subject = str((item or {}).get("title") or proposal.get("subject") or "").strip()
        found.append(
            {
                "id": str(row["id"]),
                "question": f"Which is right about “{subject}”?"
                if subject
                else " ".join(str(row.get("question") or "").split()),
                "item_id": str(item["id"]) if item else None,
                "current": " ".join(str((item or {}).get("statement") or "").split()) or None,
                "current_by": _names(viewer, old_side - evidence["people"])[:2],
                "newer": " ".join(str((proposal.get("payload") or {}).get("statement") or "").split()) or None,
                "newer_by": _names(viewer, evidence["people"])[:2],
                "people": len(old_side | evidence["people"]),
                "conversations": len(evidence["threads"]),
                "used_in": int(used.get(str(item["id"]), 0)) if item else 0,
                "requested_at": row.get("requested_at"),
                "last_seen": evidence["last"] or row.get("requested_at"),
                "settle_url": settle_path(str(row["id"])) if can_decide(viewer.caller, dict(row)) else None,
                "page": None,
            }
        )
    return found


def _question_title(subject: str) -> str:
    text = " ".join(str(subject or "").split()).rstrip("?")
    return (text[:1].upper() + text[1:] + "?") if text else ""


def _questions(viewer: Viewer) -> tuple[list[Any], list[Any]]:
    from src.corporate_memory.open_questions import closed_groups, open_groups

    if not viewer.admin or not viewer.reads_transcripts:
        return [], []
    return open_groups(), closed_groups()


def _domain_name(domain_id: str | None, names: dict[str, str]) -> str | None:
    return names.get(domain_id) if domain_id else None


def _question_row(group: Any, names: dict[str, str]) -> dict:
    return {
        "id": f"question:{group.question_id}",
        "title": _question_title(group.subject),
        "people": int(group.distinct_users),
        "conversations": int(group.conversations),
        "wordings": max(len(group.wordings), 1),
        "last_seen": group.last_seen_at,
        "who_decides": _domain_name(group.domain_id, names),
        "href": f"/admin/improvement/questions?open={quote(group.question_id, safe='')}",
    }


def _shared_questions(open_questions: Sequence[Any], names: dict[str, str]) -> list[dict]:
    shared = [g for g in open_questions if getattr(g, "is_question", True) and int(g.distinct_users) >= SHARED_PEOPLE]
    shared.sort(key=lambda g: (int(g.distinct_users), int(g.conversations), _stamp(g.last_seen_at)), reverse=True)
    return [_question_row(g, names) for g in shared[:QUESTIONS_SHOWN]]


def _improvements(viewer: Viewer, open_questions: Sequence[Any]) -> dict[str, int | None] | None:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import TARGET_KIND_SOURCE_GAP

    if not viewer.admin:
        return None
    asked = [g for g in open_questions if getattr(g, "is_question", True)]
    shared = sum(1 for g in asked if int(g.distinct_users) >= SHARED_PEOPLE)
    return {
        "questions_shared": shared if viewer.reads_transcripts else None,
        "questions_single": len(asked) - shared if viewer.reads_transcripts else None,
        "missing_data": improvement_proposals_repo().count_open(TARGET_KIND_SOURCE_GAP, reader=org_reader()),
    }


def _settled_questions(viewer: Viewer, closed: Sequence[Any], week_start: datetime) -> list[dict]:
    found = []
    for group in closed:
        if group.decided_at is None or _stamp(group.decided_at) < week_start:
            continue
        found.append(
            {
                "id": f"question:{group.question_id}",
                "kind": QUESTION,
                "title": _question_title(group.subject),
                "answer": " ".join(str(group.note or "").split()) or None,
                "decided_by": _decider(viewer, group.decided_by),
                "at": group.decided_at,
                "people": int(group.distinct_users),
            }
        )
    return found


def _daily(events: Sequence[dict], moment: datetime) -> list[dict]:
    today = moment.astimezone(UTC).date()
    days = [today - timedelta(days=offset) for offset in range(FORTNIGHT.days - 1, -1, -1)]
    counts = {day: {"learned": 0, "changed": 0} for day in days}
    for event in events:
        day = _stamp(event["at"]).astimezone(UTC).date()
        if day in counts and event["kind"] in (LEARNED, CHANGED):
            counts[day][event["kind"]] += 1
    return [{"day": day.isoformat(), **counts[day]} for day in days]


def _teachers(events: Sequence[dict]) -> tuple[list[dict], int]:
    tally: dict[str, int] = {}
    for event in events:
        if event["kind"] not in (LEARNED, CHANGED):
            continue
        for name in {s["name"] for s in event["sources"] if s.get("name")}:
            tally[name] = tally.get(name, 0) + 1
    ranked = sorted(tally.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"name": name, "facts": count} for name, count in ranked[:GROWTH_LIMIT]], len(tally)


def _grown_pages(events: Sequence[dict]) -> list[dict]:
    tally: dict[str, dict[str, Any]] = {}
    for event in events:
        page = event.get("page")
        if event["kind"] not in (LEARNED, CHANGED) or not page:
            continue
        entry = tally.setdefault(page["url"], {"title": page["title"], "url": page["url"], "facts": 0})
        entry["facts"] += 1
    return sorted(tally.values(), key=lambda e: (-e["facts"], e["title"]))[:GROWTH_LIMIT]


def _settled_at(row: Mapping[str, Any]) -> Any:
    return row.get("decided_at") or row.get("closed_at") or row.get("updated_at")


def _kept_statement(viewer: Viewer, item: Mapping[str, Any] | None, kept: Mapping[str, Any] | None) -> str | None:
    if item is None or kept is None or not _item_visible(viewer, item, kept):
        return None
    return str(kept.get("statement") or "") or None


def _lost_agreement(proposal: Mapping[str, Any]) -> bool:
    agreement = (proposal.get("payload") or {}).get(AGREEMENT_KEY)
    return isinstance(agreement, dict) and bool(agreement.get("lost_to"))


def _settled_in_review(row: Mapping[str, Any], proposals: dict[str, dict]) -> bool:
    proposal = proposals.get(str(row.get("origin_ref") or "")) or {}
    return proposal.get("status") in (STATUS_APPLIED, STATUS_REJECTED) and not _lost_agreement(proposal)


def _settled_events(viewer: Viewer, since: datetime) -> tuple[list[dict], bool]:
    from src.repositories import company_decisions_repo, decision_requests_repo, memory_items_repo
    from src.repositories.decision_requests_pg import DECIDED, WITHDRAWN

    repo = decision_requests_repo()
    proposals: dict[str, dict] = {}
    items: dict[str, dict] = {}

    def keep(rows: list[dict]) -> list[dict]:
        found_proposals, found_items = _conflict_items(rows)
        proposals.update(found_proposals)
        items.update(found_items)
        return [
            r
            for r in rows
            if (r["status"] == DECIDED or _settled_in_review(r, proposals))
            and _conflict_visible(viewer, r, _conflict_item(r, proposals, items), proposals)
        ]

    shown, cut = _scan(
        lambda until: repo.memory_conflicts(
            statuses=[DECIDED, WITHDRAWN], since=since, limit=SOURCE_LIMIT, until=until, by_settled=True
        ),
        keep,
        _settled_at,
    )
    decisions = company_decisions_repo().get_many(str(r["decision_id"]) for r in shown if r.get("decision_id"))
    rejected = [
        (str(r["id"]), str(item["id"]), _stamp(_settled_at(r)))
        for r in shown
        if r["status"] != DECIDED
        and (proposals.get(str(r.get("origin_ref") or "")) or {}).get("status") == STATUS_REJECTED
        and (item := _conflict_item(r, proposals, items)) is not None
    ]
    kept = memory_items_repo().revisions_at(rejected, reader=org_reader()) if rejected else {}
    events = []
    for row in shown:
        item = _conflict_item(row, proposals, items)
        if row["status"] == DECIDED:
            decision = decisions.get(str(row.get("decision_id") or "")) or {}
            fact = decision.get("statement") or row.get("question") or ""
            reason = decision.get("rationale") or row.get("close_note")
            decider = str(decision.get("decided_by_name") or "").strip() or None
        else:
            proposal = proposals.get(str(row.get("origin_ref") or "")) or {}
            applied = proposal.get("status") == STATUS_APPLIED
            fact = (
                (proposal.get("payload") or {}).get("statement")
                if applied
                else _kept_statement(viewer, item, kept.get(str(row["id"])))
            )
            reason = row.get("close_note")
            decider = _decider(viewer, proposal.get("decided_by") or row.get("closed_by"))
        events.append(
            _event(
                SETTLED,
                event_id=f"settled:{row['id']}",
                at=_settled_at(row),
                fact=fact or row.get("question") or "",
                item_id=str(item["id"]) if item else None,
                reason=reason,
                decided_by=decider,
            )
        )
    return events, cut


def _attach_pages(viewer: Viewer, records: Sequence[dict]) -> None:
    from src.brain_pages.sync import page_links_for_items

    ids = [str(r["item_id"]) for r in records if r.get("item_id")]
    links = page_links_for_items(ids, viewer.user) if ids else {}
    for record in records:
        link = links.get(str(record.get("item_id") or ""))
        record["page"] = dict(link) if link else None


def _stamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.min.replace(tzinfo=UTC)


def learned(user: dict, *, days: int, now: datetime | None = None) -> dict[str, Any]:
    from src.brain_pages.load import domain_names

    viewer = _viewer(user)
    moment = now or datetime.now(UTC)
    since = moment - max(timedelta(days=days), FORTNIGHT)
    week_start = moment - WEEK
    revisions, _, revisions_cut = _revision_events(viewer, since)
    removed, removed_cut = _removed_events(viewer, since)
    refused, refused_cut = _refused_events(viewer, since)
    settled_events, settled_cut = _settled_events(viewer, since)
    cut = revisions_cut or removed_cut or refused_cut or settled_cut
    events = [*revisions, *removed, *refused, *settled_events]
    events.sort(key=lambda e: (_stamp(e["at"]), e["id"]), reverse=True)
    conflicts = _open_conflicts(viewer, week_start)
    conflicts.sort(key=lambda c: (c["people"], c["conversations"], c["used_in"], _stamp(c["last_seen"])), reverse=True)
    _attach_pages(viewer, [*events, *conflicts])
    open_questions, closed_questions = _questions(viewer)
    names = domain_names() if open_questions else {}
    recent = [e for e in events if _stamp(e["at"]) >= week_start]
    before = [e for e in events if moment - FORTNIGHT <= _stamp(e["at"]) < week_start]

    def tally(rows: Sequence[dict]) -> dict[str, int]:
        return {kind: sum(1 for e in rows if e["kind"] == kind) for kind in (LEARNED, CHANGED, REMOVED, SETTLED)}

    teachers, people = _teachers(recent)
    settled = [
        *_settled_questions(viewer, closed_questions, week_start),
        *(
            {
                "id": e["id"],
                "kind": CONTRADICTION,
                "title": e["fact"],
                "answer": e["fact"],
                "decided_by": e["decided_by"],
                "at": e["at"],
                "people": 0,
            }
            for e in recent
            if e["kind"] == SETTLED
        ),
    ]
    settled.sort(key=lambda s: _stamp(s["at"]), reverse=True)
    shown_since = moment - timedelta(days=days)
    return {
        "days": days,
        "week": {
            **tally(recent),
            REFUSED: sum(1 for e in recent if e["kind"] == REFUSED) if viewer.admin else None,
            "contradictions_open": len(conflicts),
            "people": people,
        },
        "last_week": tally(before),
        "daily": _daily(events, moment),
        "questions": _shared_questions(open_questions, names),
        "improvements": _improvements(viewer, open_questions),
        "settled": settled,
        "teachers": teachers,
        "pages": _grown_pages(recent),
        "contradictions": conflicts,
        "events": [e for e in events if _stamp(e["at"]) >= shown_since],
        "sees_refused": viewer.admin,
        "events_cut": cut,
    }
