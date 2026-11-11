from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from functools import partial
from typing import Any, TypedDict

from src.corporate_memory.scope import MemoryReader
from src.repositories import (
    agent_exchanges_repo,
    agent_questions_repo,
    agents_repo,
    artifact_comments_repo,
    artifact_reads_repo,
    capability_evidence_repo,
    certification_requests_repo,
    chat_message_feedback_repo,
    help_records_repo,
    improvement_proposals_repo,
    session_topics_repo,
)

DEFAULT_CAP = 500
PERSON_KINDS = ("artifact_shared", "question_answered", "memory_taught", "certification_resolved")
AGENT_KINDS = ("artifact_shared", "delegation_served", "agent_task_delivered", "channel_answer")
ASKED_KINDS = tuple(dict.fromkeys(PERSON_KINDS + AGENT_KINDS))
SUMMARIES = {
    "artifact_shared": "{holder} made an artifact you read or commented on.",
    "question_answered": "{holder} answered your agent's question.",
    "delegation_served": "{holder} did a piece of work you handed to it.",
    "agent_task_delivered": "{holder} answered a question for you.",
    "memory_taught": "{holder} taught Agnes something you approved.",
    "certification_resolved": "{holder} resolved your certification request.",
    "channel_answer": "You gave an answer from {holder} a thumbs-up.",
    "help_recorded": "{holder} recorded that it helped you, and you confirmed it.",
}


class EvidenceItem(TypedDict):
    evidence_key: str
    kind: str
    ref: str
    holder_kind: str
    holder_id: str
    receiver_user_id: str
    occurred_at: datetime
    thread_id: str | None


def evidence_key(kind: str, ref: str, holder_kind: str, holder_id: str, receiver_user_id: str) -> str:
    joined = f"{kind}|{ref}|{holder_kind}|{holder_id}|{receiver_user_id}"
    return "ev_" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:32]


def summary(kind: str, holder_name: str) -> str:
    return SUMMARIES.get(kind, "{holder} did something for you.").format(holder=holder_name or "Someone")


def _item(
    kind: str, ref: str, holder_kind: str, holder_id: str, receiver: str, at: datetime, thread: str | None
) -> EvidenceItem:
    return {
        "evidence_key": evidence_key(kind, ref, holder_kind, holder_id, receiver),
        "kind": kind,
        "ref": ref,
        "holder_kind": holder_kind,
        "holder_id": holder_id,
        "receiver_user_id": receiver,
        "occurred_at": at,
        "thread_id": thread,
    }


def _plain(kind: str, holder_kind: str, rows: Iterable[dict[str, Any]]) -> list[EvidenceItem]:
    return [
        _item(
            kind,
            str(r["ref"]),
            holder_kind,
            str(r["holder_id"]),
            str(r["receiver_user_id"]),
            r["occurred_at"],
            r.get("thread_id"),
        )
        for r in rows
        if r.get("holder_id") and r.get("receiver_user_id") and r.get("occurred_at") is not None
    ]


def _artifacts(
    since: datetime, limit: int, *, owner: str | None = None, agent: str | None = None, receiver: str | None = None
) -> list[EvidenceItem]:
    filters = {"owner_user_id": owner, "agent_id": agent, "receiver_id": receiver}
    rows = artifact_reads_repo().capability_evidence(since=since, limit=limit, **filters)
    rows += artifact_comments_repo().capability_evidence(since=since, limit=limit, **filters)
    first: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        pair = (str(r["ref"]), str(r["receiver_user_id"]))
        if pair not in first or r["occurred_at"] < first[pair]["occurred_at"]:
            first[pair] = r
    items: list[EvidenceItem] = []
    for (ref, who), r in first.items():
        holders: list[tuple[str, str]] = []
        if agent is None and r.get("owner_user_id"):
            holders.append(("person", str(r["owner_user_id"])))
        if owner is None and r.get("created_by_agent_id"):
            holders.append(("agent", str(r["created_by_agent_id"])))
        for holder_kind, holder_id in holders:
            items.append(_item("artifact_shared", ref, holder_kind, holder_id, who, r["occurred_at"], None))
    return items


def _person_sources(since: datetime, limit: int, holder: str | None, receiver: str | None) -> list[EvidenceItem]:
    readers: list[tuple[str, Callable[..., list[dict[str, Any]]]]] = [
        ("question_answered", agent_questions_repo().capability_evidence),
        (
            "memory_taught",
            partial(improvement_proposals_repo().capability_evidence, reader=MemoryReader.organisation()),
        ),
        ("certification_resolved", certification_requests_repo().capability_evidence),
    ]
    items: list[EvidenceItem] = []
    for kind, read in readers:
        items += _plain(kind, "person", read(since=since, limit=limit, holder_id=holder, receiver_id=receiver))
    return items


def _agent_sources(since: datetime, limit: int, agent: str | None, receiver: str | None) -> list[EvidenceItem]:
    readers: list[tuple[str, Callable[..., list[dict[str, Any]]]]] = [
        ("delegation_served", capability_evidence_repo().delegations_served),
        ("agent_task_delivered", agent_exchanges_repo().capability_evidence),
        ("channel_answer", chat_message_feedback_repo().capability_evidence),
    ]
    items: list[EvidenceItem] = []
    for kind, read in readers:
        items += _plain(kind, "agent", read(since=since, limit=limit, agent_id=agent, receiver_id=receiver))
    return items


def _clean(items: list[EvidenceItem], cap: int) -> list[EvidenceItem]:
    agent_ids = sorted({i["holder_id"] for i in items if i["holder_kind"] == "agent"})
    agents = agents_repo().get_by_ids(agent_ids) if agent_ids else {}
    seen: set[str] = set()
    kept: list[EvidenceItem] = []
    for item in sorted(items, key=lambda i: (i["occurred_at"], i["evidence_key"]), reverse=True):
        if item["evidence_key"] in seen:
            continue
        receiver = item["receiver_user_id"]
        if item["holder_kind"] == "person" and item["holder_id"] == receiver:
            continue
        if item["holder_kind"] == "agent":
            agent = agents.get(item["holder_id"])
            if agent is None or agent.get("deleted_at") is not None or agent.get("owner_user_id") == receiver:
                continue
        seen.add(item["evidence_key"])
        kept.append(item)
        if len(kept) >= cap:
            break
    return kept


def derive_for_holder(
    holder_kind: str, holder_id: str, *, since: datetime, cap: int = DEFAULT_CAP
) -> list[EvidenceItem]:
    if holder_kind == "person":
        per_kind = max(1, cap // len(PERSON_KINDS))
        items = _artifacts(since, per_kind, owner=holder_id) + _person_sources(since, per_kind, holder_id, None)
    elif holder_kind == "agent":
        per_kind = max(1, cap // len(AGENT_KINDS))
        items = _artifacts(since, per_kind, agent=holder_id) + _agent_sources(since, per_kind, holder_id, None)
    else:
        return []
    return _clean(items, cap)


def derive_for_receiver(user_id: str, *, since: datetime, cap: int = DEFAULT_CAP) -> list[EvidenceItem]:
    per_kind = max(1, cap // len(ASKED_KINDS))
    items = (
        _artifacts(since, per_kind, receiver=user_id)
        + _person_sources(since, per_kind, None, user_id)
        + _agent_sources(since, per_kind, None, user_id)
    )
    return _clean(items, cap)


def derive_between(
    receiver: str, holders: Iterable[tuple[str, str]], *, since: datetime, cap: int = DEFAULT_CAP
) -> list[EvidenceItem]:
    items: list[EvidenceItem] = []
    for holder_kind, holder_id in holders:
        if holder_kind == "person":
            per_kind = max(1, cap // len(PERSON_KINDS))
            items += _artifacts(since, per_kind, owner=holder_id, receiver=receiver)
            items += _person_sources(since, per_kind, holder_id, receiver)
        elif holder_kind == "agent":
            per_kind = max(1, cap // len(AGENT_KINDS))
            items += _artifacts(since, per_kind, agent=holder_id, receiver=receiver)
            items += _agent_sources(since, per_kind, holder_id, receiver)
    return _clean(items, cap)


def topics_for(items: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    listed = [i for i in items if i.get("thread_id")]
    if not listed:
        return {}
    nodes = session_topics_repo().nodes_for_threads(sorted({str(i["thread_id"]) for i in listed}), source="chat")
    return {i["evidence_key"]: nodes[str(i["thread_id"])] for i in listed if str(i["thread_id"]) in nodes}


def confirmed_help(holder_kind: str, holder_id: str, since: datetime, *, unlinked: bool = False) -> list[EvidenceItem]:
    rows = help_records_repo().confirmed_for(holder_kind, holder_id, since, unlinked=unlinked)
    return [
        _item(
            "help_recorded",
            str(r["id"]),
            holder_kind,
            holder_id,
            str(r["helped_user_id"]),
            r["recorded_at"],
            r.get("session_id"),
        )
        for r in rows
    ]
