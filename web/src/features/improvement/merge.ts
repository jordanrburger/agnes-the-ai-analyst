import type { ImprovementApi } from './api'
import type { StatementDraft } from './edit-statement'
import type { MergeBody, MergeResult, ProposalSummary } from './types'

const sameSet = (left: readonly string[], right: readonly string[]) =>
  left.length === right.length && left.every((value) => right.includes(value))

const collapsed = (text: string) => text.split(/\s+/).filter(Boolean).join(' ')

export function mergeTargets(
  proposal: ProposalSummary,
  waiting: readonly ProposalSummary[],
): ProposalSummary[] {
  return waiting.filter(
    (other) =>
      other.id !== proposal.id &&
      other.can_merge &&
      other.action === proposal.action &&
      (other.target_id ?? null) === (proposal.target_id ?? null) &&
      other.scope === proposal.scope &&
      sameSet(other.domain_ids, proposal.domain_ids),
  )
}

export const mergedDraft = (keep: ProposalSummary, other: ProposalSummary): StatementDraft => ({
  title: keep.title,
  statement: `${keep.statement.trim()} ${other.statement.trim()}`.trim(),
})

export function mergeBody(
  keep: ProposalSummary,
  other: ProposalSummary,
  draft: StatementDraft,
): MergeBody {
  return {
    other_id: other.id,
    statement: draft.statement,
    expected_statement: keep.statement,
    expected_other_statement: other.statement,
    ...(collapsed(draft.title) !== collapsed(keep.title) ? { title: draft.title } : {}),
  }
}

export function mergeMessage(checks: MergeResult['checks']): string {
  if (checks === 'budget_spent')
    return "Merged. Today's check budget is spent, so the checks run when it resets."
  if (checks === 'disabled')
    return 'Merged. Memory checks are off, so nothing runs until an admin turns them on.'
  if (checks === 'waiting') return 'Merged. The checks run again on the next check run.'
  return 'Merged. The checks run again on the new statement.'
}

export async function allWaiting(client: ImprovementApi): Promise<ProposalSummary[]> {
  const waiting: ProposalSummary[] = []
  let cursor: string | undefined
  do {
    const page = await client.proposalPage({ status: 'open', ...(cursor ? { cursor } : {}) })
    waiting.push(...page.proposals)
    cursor = page.next_cursor ?? undefined
  } while (cursor)
  return waiting
}
