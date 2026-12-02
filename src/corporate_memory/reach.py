from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from src.corporate_memory.scope import ALL, KIND_GROUP, MemoryReader, Scope

logger = logging.getLogger(__name__)

REACH_GROUPS = "groups"
REACH_EVERYONE = "everyone"
AUTOPILOT_REACHES = (REACH_GROUPS, REACH_EVERYONE)
NARROW_SENSITIVE_DOMAIN = "sensitive_domain"
NARROW_SECRET = "secret"
NARROW_PRIVATE_SOURCE = "private_source"
NARROW_DELETED_DOMAIN = "deleted_domain"
WIDENED_BY = "agnes-autopilot"
SECRET_REASON = "It holds a secret, such as a key, a token or a password, so Agnes does not keep it for everyone."


def autopilot_reach() -> str:
    from app.instance_config import get_value

    value = get_value("corporate_memory_v2", "autopilot_reach", default=REACH_GROUPS)
    return value if value in AUTOPILOT_REACHES else REACH_GROUPS


def reaches_everyone() -> bool:
    from src.corporate_memory.autopilot import autopilot_on

    return autopilot_reach() == REACH_EVERYONE and autopilot_on()


def _listed_sensitive_domains() -> list[str]:
    from app.instance_config import get_value

    raw = get_value("corporate_memory_v2", "sensitive_domains", default=None)
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(name).strip() for name in raw if isinstance(name, str) and name.strip()]


def sensitive_domain_ids() -> frozenset[str]:
    listed = {name.casefold() for name in _listed_sensitive_domains()}
    if not listed:
        return frozenset()
    from src.repositories import memory_domains_repo

    found = set()
    for domain in memory_domains_repo().list(limit=1000):
        names = {str(domain.get(key) or "").casefold() for key in ("id", "slug", "name")}
        if names & listed:
            found.add(str(domain["id"]))
    return frozenset(found)


_CREDENTIAL_RE = re.compile(
    r"(?i)\b(?:pass(?:word|wd|phrase)?|pwd|heslo|secret|api[ _-]?key|access[ _-]?key|token|credentials?)\b"
    r"[^\n:=]{0,20}?(?:=|:|\bis\b|\bje\b)\s*[\"'`]?(?=[^\s\"'`]*[0-9!#$%^&*+=?_-])[^\s\"'`]{6,}"
)
_URL_CREDENTIAL_RE = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]+@", re.IGNORECASE)


def holds_secret(*texts: Any) -> bool:
    from src.store_guardrails.static_scan import secret_findings

    return any(secret_findings(str(text)) for text in texts if text)


def may_hold_credential(*texts: Any) -> bool:
    if holds_secret(*texts):
        return True
    return any(_CREDENTIAL_RE.search(str(t)) or _URL_CREDENTIAL_RE.search(str(t)) for t in texts if t)


def narrow_reason(
    domain_ids: Iterable[Any], texts: Iterable[Any], private: Collection[str], *, private_source: bool = False
) -> str | None:
    if {str(d) for d in domain_ids or []} & set(private):
        return NARROW_SENSITIVE_DOMAIN
    if may_hold_credential(*texts):
        return NARROW_SECRET
    if private_source:
        return NARROW_PRIVATE_SOURCE
    return None


def is_group_scope(scope: Any) -> bool:
    try:
        return Scope.parse(str(scope or ALL)).kind == KIND_GROUP
    except ValueError:
        return False


def widened_scope_for(scope: str, domain_ids: Iterable[Any], texts: Iterable[Any], private: Collection[str]) -> str:
    if is_group_scope(scope) and narrow_reason(domain_ids, texts, private) is None:
        return ALL
    return scope


def _payload_texts(payload: Mapping[str, Any]) -> list[Any]:
    return [payload.get("title"), payload.get("statement")]


def widening_allowed(proposal: Mapping[str, Any], target_scope: str | None) -> bool:
    payload = proposal.get("payload") or {}
    if str(payload.get("scope") or ALL) != ALL or not is_group_scope(target_scope):
        return False
    if not reaches_everyone():
        return False
    domains = set(payload.get("domain_ids") or [])
    target = proposal.get("target_id")
    if target:
        from src.repositories import memory_items_repo

        item = memory_items_repo().get(str(target), reader=MemoryReader.organisation()) or {}
        domains |= set(item.get("domain_ids") or [])
        if item.get("id") and memory_items_repo().private_source_ids(
            [str(item["id"])], reader=MemoryReader.organisation()
        ):
            return False
    return narrow_reason(domains, _payload_texts(payload), sensitive_domain_ids()) is None


@dataclass
class Widening:
    dry_run: bool
    items: list[dict[str, Any]] = field(default_factory=list)
    proposals: list[dict[str, Any]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "widened_items": len(self.items),
            "widened_proposals": len(self.proposals),
            "kept_narrow": len(self.kept),
            "items": self.items,
            "proposals": self.proposals,
            "kept": self.kept,
        }


def _audit(actor_id: str | None, resource: str, params: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(user_id=actor_id, action="memory.reach_widened", resource=resource, params=params, result="success")


def _live_domain_ids() -> frozenset[str]:
    from src.repositories import memory_domains_repo

    return frozenset(str(d["id"]) for d in memory_domains_repo().list(limit=1000))


def _revise_to_everyone(row: Mapping[str, Any]) -> dict[str, Any] | None:
    from src.repositories import memory_items_repo
    from src.repositories.memory_items_pg import ITEM_ACTIVE
    from src.sharepoint_access.dependencies import SubjectKind, file_sets, record
    from src.sharepoint_access.manifest import memory_revision_subject_id

    repo = memory_items_repo()
    item_id = str(row["id"])
    previous = memory_revision_subject_id(row)
    files = file_sets(SubjectKind.MEMORY_REVISION, [previous])[previous]
    with repo.transaction() as conn:
        if repo.lock_items([item_id], conn=conn).get(item_id) != ITEM_ACTIVE:
            return None
        current = repo.get(item_id, conn=conn, reader=MemoryReader.organisation())
        if current is None or current["revision"] != row["revision"] or current["scope"] != row["scope"]:
            return None
        revised = repo.add_revision(
            item_id,
            title=current["title"],
            statement=current["statement"],
            entities=current.get("entities"),
            scope=ALL,
            domain_ids=list(current.get("domain_ids") or []),
            proposal_id=current.get("proposal_id"),
            created_by=WIDENED_BY,
            conn=conn,
        )
        if not files.unknown:
            record(SubjectKind.MEMORY_REVISION, memory_revision_subject_id(revised), files.files, conn=conn)
        return revised


def _widen_items(widening: Widening, private: frozenset[str], actor_id: str | None) -> set[str]:
    from src.repositories import memory_items_repo

    reader = MemoryReader.organisation()
    repo = memory_items_repo()
    grouped = [row for row in repo.list_active_for_delivery(reader=reader) if is_group_scope(row.get("scope"))]
    private_sources = repo.private_source_ids([str(row["id"]) for row in grouped], reader=reader)
    live_domains = _live_domain_ids() if grouped else frozenset()
    widened: set[str] = set()
    for row in grouped:
        item_id = str(row["id"])
        domains = {str(d) for d in row.get("domain_ids") or []}
        reason = narrow_reason(
            domains,
            (row.get("title"), row.get("statement")),
            private,
            private_source=item_id in private_sources,
        )
        if reason is None and not domains <= live_domains:
            reason = NARROW_DELETED_DOMAIN
        entry = {"id": item_id, "title": row.get("title"), "from_scope": row.get("scope")}
        if reason is not None:
            widening.kept.append({**entry, "kind": "item", "reason": reason})
            continue
        if not widening.dry_run:
            revised = _revise_to_everyone(row)
            if revised is None:
                logger.info("brain reach: item %s changed during widening; the next run widens it", item_id)
                continue
            entry["revision"] = revised.get("revision")
            _audit(
                actor_id,
                f"memory_item:{item_id}",
                {"item_id": item_id, "from_scope": row.get("scope"), "to_scope": ALL, "revision": entry["revision"]},
            )
        widened.add(item_id)
        widening.items.append(entry)
    return widened


def _widen_proposals(widening: Widening, private: frozenset[str], actor_id: str | None) -> None:
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import TARGET_KIND_MEMORY

    reader = MemoryReader.organisation()
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    for proposal in proposals.open_for_target_kind(TARGET_KIND_MEMORY, reader=reader):
        payload = proposal.get("payload") or {}
        scope = str(payload.get("scope") or ALL)
        if not is_group_scope(scope):
            continue
        proposal_id = str(proposal["id"])
        domains = set(payload.get("domain_ids") or [])
        target = proposal.get("target_id")
        private_source = False
        if target:
            item = items.get(str(target), reader=reader) or {}
            domains |= set(item.get("domain_ids") or [])
            private_source = bool(items.private_source_ids([str(target)], reader=reader))
        entry = {"id": proposal_id, "title": payload.get("title") or proposal.get("subject"), "from_scope": scope}
        reason = narrow_reason(domains, _payload_texts(payload), private, private_source=private_source)
        if reason is not None:
            widening.kept.append({**entry, "kind": "proposal", "reason": reason})
            continue
        if not widening.dry_run:
            if not proposals.set_payload_value(proposal_id, "scope", ALL):
                continue
            _audit(
                actor_id,
                f"improvement_proposal:{proposal_id}",
                {"proposal_id": proposal_id, "from_scope": scope, "to_scope": ALL},
            )
        widening.proposals.append(entry)


def widen_to_everyone(*, actor_id: str | None, dry_run: bool = False) -> Widening:
    private = sensitive_domain_ids()
    widening = Widening(dry_run=dry_run)
    _widen_items(widening, private, actor_id)
    _widen_proposals(widening, private, actor_id)
    logger.info(
        "brain reach: %s %d items and %d open proposals to everyone, kept %d narrow",
        "would widen" if dry_run else "widened",
        len(widening.items),
        len(widening.proposals),
        len(widening.kept),
    )
    return widening
