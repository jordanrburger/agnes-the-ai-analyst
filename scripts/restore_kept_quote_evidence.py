from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.corporate_memory.scope import MemoryReader

CHAT_SOURCE = "chat"
RESTORED_REASON = "quote still in the conversation"
DESCRIPTION = (
    "Restore the signal evidence of the given proposals that a conversation re-read withdrew although the "
    "conversation still contains its quote word for word (spacing and case aside). Reads only, unless --apply; "
    "--apply needs --expect with the exact evidence ids and stops without writing when they differ. Each restored "
    "row writes a memory.evidence_restored audit row carrying --ticket. No proposal is opened or closed; open "
    "retire or update proposals on the affected items are listed for a person to decide."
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
) -> list[Finding]:
    from src.corporate_memory.withdrawal import quoted_in

    rows: list[dict[str, Any]] = []
    for proposal_id in proposal_ids:
        proposal = load_proposal(proposal_id)
        if proposal is None:
            raise SystemExit(f"proposal {proposal_id} not found")
        rows.extend(_withdrawn_signal_rows(proposal))
    threads = sorted({str(row["thread_id"]) for row in rows if row.get("source") == CHAT_SOURCE})
    records = load_records(threads) if threads else {}
    findings: list[Finding] = []
    for row in sorted(rows, key=lambda r: str(r["id"])):
        thread_id = str(row.get("thread_id") or "")
        if row.get("source") != CHAT_SOURCE:
            outcome = "skip: not a chat conversation"
        else:
            record = records.get(thread_id)
            if record is None or not record.has_conversation:
                outcome = "skip: conversation gone"
            elif quoted_in(record.messages)(row):
                outcome = "restore"
            else:
                outcome = "skip: quote no longer in the conversation"
        findings.append(Finding(str(row["id"]), str(row["proposal_id"]), thread_id, outcome))
    return findings


def _open_withdrawal_follow_ups(proposal_ids: Sequence[str]) -> list[str]:
    from src.repositories import improvement_proposals_repo, memory_items_repo

    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    reader = MemoryReader.organisation()
    lines: list[str] = []
    with items.transaction() as conn:
        for item_id in items.active_ids_from_proposals(list(proposal_ids), conn=conn, reader=reader):
            for action in ("retire", "update"):
                if proposals.has_open_for_target(target_id=item_id, action=action, conn=conn, reader=reader):
                    lines.append(f"item {item_id} has an open {action} proposal; decide it in Review")
    return lines


def restore(findings: Sequence[Finding], expect: Sequence[str], *, ticket: str) -> list[dict[str, Any]]:
    from src.audit_helpers import log_safe
    from src.repositories import improvement_proposals_repo, memory_items_repo

    wanted = sorted(f.evidence_id for f in findings if f.outcome == "restore")
    with memory_items_repo().transaction() as conn:
        restored = improvement_proposals_repo().restore_signal_evidence(wanted, conn=conn)
        if sorted(str(row["id"]) for row in restored) != sorted(expect):
            raise RuntimeError("restored rows differ from --expect; rolled back")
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
    args = parser.parse_args(argv)

    from app.worker.kinds_session_facets import chat_capture_records
    from src.repositories import improvement_proposals_repo

    proposals = improvement_proposals_repo()
    findings = survey(
        args.proposal,
        load_proposal=lambda pid: proposals.get(pid, reader=MemoryReader.organisation()),
        load_records=chat_capture_records,
    )
    for finding in findings:
        print(f"{finding.evidence_id}  {finding.proposal_id}  {finding.thread_id}  {finding.outcome}")
    candidates = sorted(f.evidence_id for f in findings if f.outcome == "restore")
    print(f"{len(candidates)} of {len(findings)} withdrawn signal evidence rows would be restored")
    if args.expect and candidates != sorted(args.expect):
        print(f"expected {sorted(args.expect)}, found {candidates}; nothing written", file=sys.stderr)
        return 2
    if not args.apply:
        print("dry run: nothing written")
        return 0
    if not args.expect:
        print("--apply needs --expect with the exact evidence ids; nothing written", file=sys.stderr)
        return 2
    restored = restore(findings, args.expect, ticket=args.ticket)
    print(f"restored {len(restored)} evidence rows")
    for line in _open_withdrawal_follow_ups(args.proposal):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
