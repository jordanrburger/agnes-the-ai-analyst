from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.corporate_memory.scope import MemoryReader

CHAT_SOURCE = "chat"
RESTORED_REASON = "quote still in the conversation"
DESCRIPTION = (
    "Restore the signal evidence of the given proposals that a conversation re-read withdrew although the "
    "conversation still contains its quote word for word (spacing and case aside). Reads only, unless --apply; "
    "--apply needs --expect with the exact evidence ids and stops without writing when they differ. Each restored "
    "row writes a memory.evidence_restored audit row carrying --ticket. A row whose proposal still has live evidence "
    "from the same conversation was withdrawn as a superseded duplicate and is never restored. No proposal is "
    "opened or closed: --apply refuses while an affected item has an open retire or update proposal not named in "
    "--allow-open-proposals, and rolls back if one would appear. Restored rows are marked as kept by quote, so Loop "
    "health does not list them as unbacked."
)


@dataclass(frozen=True)
class Finding:
    evidence_id: str
    proposal_id: str
    thread_id: str
    outcome: str


def _withdrawn_signal_rows(proposal: Mapping[str, Any]) -> list[dict[str, Any]]:
    return [
        row
        for row in proposal.get("evidence") or []
        if row.get("evidence_kind") == "signal" and row.get("withdrawn_at") is not None
    ]


def survey(
    proposal_ids: Sequence[str],
    *,
    load_proposal: Callable[[str], Mapping[str, Any] | None],
    load_records: Callable[[list[str]], Mapping[str, Any]],
    min_chars: int,
) -> list[Finding]:
    from src.corporate_memory.withdrawal import quoted_in

    rows: list[dict[str, Any]] = []
    live: set[tuple[str, str, str]] = set()
    for proposal_id in proposal_ids:
        proposal = load_proposal(proposal_id)
        if proposal is None:
            raise SystemExit(f"proposal {proposal_id} not found")
        rows.extend(_withdrawn_signal_rows(proposal))
        live.update(
            (str(row["proposal_id"]), str(row.get("source") or ""), str(row.get("thread_id") or ""))
            for row in proposal.get("evidence") or []
            if row.get("evidence_kind") == "signal" and row.get("withdrawn_at") is None
        )
    threads = sorted({str(row["thread_id"]) for row in rows if row.get("source") == CHAT_SOURCE})
    records = load_records(threads) if threads else {}
    findings: list[Finding] = []
    for row in sorted(rows, key=lambda r: str(r["id"])):
        thread_id = str(row.get("thread_id") or "")
        if row.get("source") != CHAT_SOURCE:
            outcome = "skip: not a chat conversation"
        elif (str(row["proposal_id"]), CHAT_SOURCE, thread_id) in live:
            outcome = "skip: the proposal still has live evidence from this conversation"
        else:
            record = records.get(thread_id)
            if record is None or not record.has_conversation:
                outcome = "skip: conversation gone"
            elif quoted_in(record.messages, min_chars=min_chars)(row):
                outcome = "restore"
            else:
                outcome = "skip: quote no longer in the conversation, or shorter than the minimum"
        findings.append(Finding(str(row["id"]), str(row["proposal_id"]), thread_id, outcome))
    return findings


FOLLOW_UP_ACTIONS = ("retire", "update")


def _open_follow_ups(conn: Any, proposal_ids: Sequence[str]) -> set[tuple[str, str]]:
    from src.repositories import improvement_proposals_repo, memory_items_repo

    proposals = improvement_proposals_repo()
    reader = MemoryReader.organisation()
    return {
        (item_id, action)
        for item_id in memory_items_repo().active_ids_from_proposals(list(proposal_ids), conn=conn, reader=reader)
        for action in FOLLOW_UP_ACTIONS
        if proposals.has_open_for_target(target_id=item_id, action=action, conn=conn, reader=reader)
    }


def open_follow_ups(proposal_ids: Sequence[str]) -> set[tuple[str, str]]:
    from src.repositories import memory_items_repo

    with memory_items_repo().transaction() as conn:
        return _open_follow_ups(conn, proposal_ids)


class Refused(Exception):
    pass


def restore(
    findings: Sequence[Finding],
    expect: Sequence[str],
    *,
    ticket: str,
    proposal_ids: Sequence[str],
    allowed: Collection[str] = (),
) -> list[dict[str, Any]]:
    from src.audit_helpers import log_safe
    from src.repositories import improvement_proposals_repo, memory_items_repo

    items = memory_items_repo()
    wanted = sorted(f.evidence_id for f in findings if f.outcome == "restore")
    with items.transaction() as conn:
        items.lock_items(
            items.active_ids_from_proposals(list(proposal_ids), conn=conn, reader=MemoryReader.organisation()),
            conn=conn,
        )
        before = _open_follow_ups(conn, proposal_ids)
        blocking = sorted({item_id for item_id, _ in before} - set(allowed))
        if blocking:
            raise Refused(
                f"open retire or update proposals on {blocking}; decide them or name them in --allow-open-proposals"
            )
        restored = improvement_proposals_repo().restore_signal_evidence(wanted, conn=conn)
        if sorted(str(row["id"]) for row in restored) != sorted(expect):
            raise RuntimeError("restored rows differ from --expect; rolled back")
        if _open_follow_ups(conn, proposal_ids) - before:
            raise RuntimeError("restoring would file a retire or update proposal; rolled back")
    for row in restored:
        log_safe(
            user_id=None,
            action="memory.evidence_restored",
            resource=f"improvement_proposal:{row['proposal_id']}",
            params={
                "evidence_id": str(row["id"]),
                "source": row["source"],
                "thread_id": row["thread_id"],
                "ticket": ticket,
                "reason": RESTORED_REASON,
            },
            result="success",
            client_kind="system",
        )
    return restored


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--proposal", action="append", required=True, help="a proposal whose evidence to look at")
    parser.add_argument("--expect", action="append", default=[], help="an evidence id expected to be restored")
    parser.add_argument("--ticket", required=True, help="the ticket recorded on each audit row")
    parser.add_argument("--apply", action="store_true", help="write; without it nothing changes")
    parser.add_argument(
        "--allow-open-proposals",
        action="append",
        default=[],
        metavar="ITEM_ID",
        help="an item whose open retire or update proposal --apply may leave in place",
    )
    args = parser.parse_args(argv)

    from app.instance_config import memory_keep_quoted_min_chars
    from app.worker.kinds_session_facets import chat_capture_records
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    findings = survey(
        args.proposal,
        load_proposal=lambda pid: proposals.get(pid, reader=MemoryReader.organisation()),
        load_records=chat_capture_records,
        min_chars=memory_keep_quoted_min_chars(),
    )
    for finding in findings:
        print(f"{finding.evidence_id}  {finding.proposal_id}  {finding.thread_id}  {finding.outcome}")
    candidates = sorted(f.evidence_id for f in findings if f.outcome == "restore")
    print(f"{len(candidates)} of {len(findings)} withdrawn signal evidence rows would be restored")
    if args.expect and candidates != sorted(args.expect):
        print(f"expected {sorted(args.expect)}, found {candidates}; nothing written", file=sys.stderr)
        return 2
    open_now = open_follow_ups(args.proposal)
    for item_id, action in sorted(open_now):
        print(f"item {item_id} has an open {action} proposal; decide it in Review")
    blocking = sorted({item_id for item_id, _ in open_now} - set(args.allow_open_proposals))
    if not args.apply:
        if blocking:
            print(f"--apply would refuse until these are decided or named in --allow-open-proposals: {blocking}")
        print("dry run: nothing written")
        return 0
    if not args.expect:
        print("--apply needs --expect with the exact evidence ids; nothing written", file=sys.stderr)
        return 2
    if blocking:
        print(
            f"open retire or update proposals on {blocking}; decide them or name them in --allow-open-proposals; nothing written",
            file=sys.stderr,
        )
        return 2
    try:
        restored = restore(
            findings,
            args.expect,
            ticket=args.ticket,
            proposal_ids=args.proposal,
            allowed=args.allow_open_proposals,
        )
    except Refused as exc:
        print(f"{exc}; nothing written", file=sys.stderr)
        return 2
    print(f"restored {len(restored)} evidence rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
