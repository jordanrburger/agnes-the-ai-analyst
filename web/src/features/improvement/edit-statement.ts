import { WAITING_STATUSES } from './format'
import type { ProposalSummary, StatementEdit, StatementEditBody } from './types'

export interface StatementDraft {
  title: string
  statement: string
}

export const draftOfStatement = (
  proposal: Pick<ProposalSummary, 'title' | 'statement'>,
): StatementDraft => ({ title: proposal.title, statement: proposal.statement })

export function canEditStatement(
  proposal: Pick<ProposalSummary, 'target_kind' | 'status' | 'can_decide'>,
): boolean {
  return (
    proposal.can_decide &&
    proposal.target_kind === 'memory' &&
    WAITING_STATUSES.includes(proposal.status) &&
    proposal.status !== 'evaluating'
  )
}

const collapsed = (text: string) => text.split(/\s+/).filter(Boolean).join(' ')

export function statementEditChanged(
  proposal: Pick<ProposalSummary, 'title' | 'statement'>,
  draft: StatementDraft,
): boolean {
  return (
    collapsed(draft.statement) !== collapsed(proposal.statement) ||
    collapsed(draft.title) !== collapsed(proposal.title)
  )
}

export function statementEditBody(
  proposal: Pick<ProposalSummary, 'title' | 'statement'>,
  draft: StatementDraft,
  discardOriginal = false,
): StatementEditBody {
  const titleChanged = collapsed(draft.title) !== collapsed(proposal.title)
  return {
    statement: draft.statement,
    expected_statement: proposal.statement,
    discard_original: discardOriginal,
    ...(titleChanged ? { title: draft.title, expected_title: proposal.title } : {}),
  }
}

export function statementEditMessage(checks: StatementEdit['checks']): string {
  if (checks === 'budget_spent')
    return "Saved. Today's check budget is spent, so the checks run when it resets."
  if (checks === 'unchanged')
    return 'Saved. The original wording is discarded; the checks are unchanged.'
  if (checks === 'disabled')
    return 'Saved. Memory checks are off, so nothing runs until an admin turns them on.'
  if (checks === 'waiting') return 'Saved. The checks run again on the next check run.'
  return 'Saved. The checks run again on the new statement.'
}
