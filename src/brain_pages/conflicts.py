from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.errors import ArtifactError
from src.brain_pages.audience import EVERYONE_KEY, autopilot
from src.brain_pages.load import org_reader

logger = logging.getLogger(__name__)

IN_SHORT_SECTION = -1
STATEMENT_CHARS = 400
MENTION_MAX = 20
GIVE_UP_AFTER = timedelta(hours=24)
COUNTS = ("conflict_comments_posted", "conflict_comments_replied", "conflict_comments_waiting")


def _flat(text: Any) -> str:
    return " ".join(str(text or "").split())


def _clip(text: str, limit: int = STATEMENT_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _live_head(artifact_id: str) -> int | None:
    from src.repositories import artifacts_repo

    row = artifacts_repo().get(artifact_id)
    if row is None or row.get("status") == "trashed" or not row.get("head_version"):
        return None
    return int(row["head_version"])


def _record(repo: Any, artifact_id: str) -> tuple[int, dict] | None:
    head = _live_head(artifact_id)
    if head is None:
        return None
    return head, repo.page_record(artifact_id, head) or {}


def _company_pages(repo: Any, item_id: str) -> list[str]:
    places = repo.item_pages([item_id]).get(item_id, [])
    return [str(p["artifact_id"]) for p in places if p.get("artifact_id") and p.get("audience_key") == EVERYONE_KEY]


def disputed_sentence(record: dict, item_id: str) -> str | None:
    sentences = record.get("sentences") or {}
    found = [
        sentences[sid]
        for sid in record.get("order") or []
        if sid in sentences and item_id in [str(i) for i in sentences[sid].get("item_ids") or []]
    ]
    body = [s for s in found if s.get("section") != IN_SHORT_SECTION] or found
    return _flat(body[0].get("text")) or None if body else None


def _spot(repo: Any, item_id: str) -> tuple[str, int, str] | None:
    for artifact_id in _company_pages(repo, item_id):
        found = _record(repo, artifact_id)
        if found is None:
            continue
        head, record = found
        if item_id not in [str(i) for i in record.get("disputed") or []]:
            continue
        sentence = disputed_sentence(record, item_id)
        if sentence:
            return artifact_id, head, sentence
    return None


def _people(user_ids: Iterable[str]) -> list[dict]:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    users = users_repo()
    rows = [users.get_by_id(u) for u in sorted(set(user_ids))]
    return [dict(r) for r in rows if r and is_person(r) and r.get("active") is not False]


def _name(row: dict) -> str:
    return str(row.get("name") or row.get("email") or "a colleague")


def _readers(artifact_id: str, people: list[dict]) -> list[dict]:
    from src.artifacts.mentions import user_can_read_thread
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None:
        return []
    return [p for p in people if user_can_read_thread(str(p["id"]), artifact, author_user_id=None)]


def _settle_link(card: Any) -> str:
    from src.company_decisions.offers import _absolute

    return _absolute(f"/settle/item/{card.public_id}")


def comment_body(card: Any, tagged: list[dict]) -> str:
    by_id = {str(p["id"]): p for p in _people(card.parties)}
    lines = []
    for reading in card.readings:
        side = next((people for label, people in card.sides if label == reading.label), frozenset())
        names = [_name(by_id[u]) for u in sorted(side) if u in by_id]
        who = " and ".join(names[:2]) if names else reading.source
        lines.append(f"- {who}: {_clip(_flat(reading.statement))}")
    mentions = " ".join(f"@{_name(p)}" for p in tagged)
    head = f"{mentions} these two disagree. Which is right?" if mentions else "These two disagree. Which is right?"
    return "\n".join([head, "", *lines, "", f"Pick a version on the decision card in Agnes: {_settle_link(card)}"])


def _post(actor: dict, artifact_id: str, version: int, sentence: str, card: Any) -> str | None:
    from src.artifacts.errors import AnchorNotFound
    from src.artifacts.service import service

    tagged = _readers(artifact_id, _people(card.parties))[:MENTION_MAX]
    body = comment_body(card, tagged)
    mentions = [str(p["id"]) for p in tagged]
    try:
        thread = service().create_comment(
            actor=actor,
            artifact_id=artifact_id,
            body=body,
            selector={"exact": sentence, "prefix": "", "suffix": ""},
            version_number=version,
            mentions=mentions,
        )
    except AnchorNotFound:
        thread = service().create_comment(
            actor=actor, artifact_id=artifact_id, body=body, version_number=version, mentions=mentions
        )
    return str(thread["id"]) if thread and thread.get("id") else None


def _open_conflicts() -> list[tuple[str, str]]:
    from src.corporate_memory.conflict_owner import contradicted_item_ids, is_conflict
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    found: list[tuple[str, str]] = []
    for item_id in sorted(repo.disputed_item_ids(reader=org_reader())):
        for row in repo.open_for_item(item_id, reader=org_reader()):
            if is_conflict(row) and item_id in contradicted_item_ids(row):
                found.append((str(row["id"]), item_id))
    return found


def post_new(actor: dict, counts: Counter[str]) -> None:
    from src.brain_pages.audience import COMPANY, proposal_in_brain
    from src.company_decisions.open_items import conflict_for_proposal
    from src.corporate_memory.sharing import DomainSharing
    from src.repositories import brain_pages_repo, improvement_proposals_repo

    repo = brain_pages_repo()
    sharing = DomainSharing.load()
    for proposal_id, item_id in _open_conflicts():
        if repo.conflict_comment(proposal_id) is not None:
            continue
        proposal = improvement_proposals_repo().get(proposal_id, reader=org_reader())
        if proposal is None or not proposal_in_brain(proposal, COMPANY, sharing):
            continue
        spot = _spot(repo, item_id)
        if spot is None:
            continue
        card = conflict_for_proposal(proposal_id)
        if card is None:
            continue
        artifact_id, version, sentence = spot
        try:
            thread_id = _post(actor, artifact_id, version, sentence, card)
        except ArtifactError:
            logger.warning("brain pages: could not comment on the conflict %s", proposal_id, exc_info=True)
            continue
        if thread_id and repo.add_conflict_comment(
            proposal_id=proposal_id, thread_id=thread_id, artifact_id=artifact_id, item_id=item_id
        ):
            counts["conflict_comments_posted"] += 1


def settled_text(proposal: dict | None, item: dict | None) -> str:
    if proposal is not None and proposal.get("status") == "applied":
        said = f"Settled: {_clip(_flat((proposal.get('payload') or {}).get('statement')))}"
    elif item is not None and item.get("status") == "active":
        said = f"Settled: {_clip(_flat(item.get('statement')))}"
    else:
        said = "Settled."
    return f"{said} The page now says so."


def _page_caught_up(repo: Any, row: dict) -> bool:
    found = _record(repo, str(row["artifact_id"]))
    if found is None:
        return True
    return str(row["item_id"]) not in [str(i) for i in found[1].get("disputed") or []]


def _overdue(row: dict) -> bool:
    created = row.get("created_at")
    return created is not None and datetime.now(UTC) - created > GIVE_UP_AFTER


def reply_settled(actor: dict, counts: Counter[str]) -> None:
    from src.artifacts.service import service
    from src.repositories import artifact_comments_repo, brain_pages_repo, improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    repo = brain_pages_repo()
    proposals = improvement_proposals_repo()
    for row in repo.open_conflict_comments():
        proposal_id = str(row["proposal_id"])
        proposal = proposals.get(proposal_id, reader=org_reader())
        if proposal is not None and proposal.get("status") in OPEN_STATUSES:
            continue
        if not _page_caught_up(repo, row) and not _overdue(row):
            counts["conflict_comments_waiting"] += 1
            continue
        item = memory_items_repo().get(str(row["item_id"]), reader=org_reader())
        text = settled_text(proposal, dict(item) if item else None)
        thread_id = str(row["thread_id"])
        try:
            thread = artifact_comments_repo().get_thread(thread_id)
            if thread is not None:
                service().reply(actor=actor, artifact_id=str(row["artifact_id"]), thread_id=thread_id, body=text)
                if thread.get("status") == "open":
                    service().set_comment_status(
                        actor=actor,
                        artifact_id=str(row["artifact_id"]),
                        thread_id=thread_id,
                        status="addressed",
                        addressed_in_version=_live_head(str(row["artifact_id"])),
                        note=text,
                    )
        except ArtifactError:
            logger.warning("brain pages: could not answer the conflict comment %s", thread_id, exc_info=True)
        repo.mark_conflict_comment_replied(proposal_id)
        counts["conflict_comments_replied"] += 1


def run(actor: dict) -> dict[str, int]:
    counts: Counter[str] = Counter()
    if not autopilot():
        return {}
    for step in (reply_settled, post_new):
        try:
            step(actor, counts)
        except Exception:
            logger.exception("brain pages: conflict comments step %s failed", step.__name__)
    return {key: int(counts[key]) for key in COUNTS}
