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
  proposal: Pick<ProposalSummary, 'statement'>,
  draft: StatementDraft,
): StatementEditBody {
  return {
    statement: draft.statement,
    expected_statement: proposal.statement,
    title: draft.title,
  }
}

export function statementEditMessage(checks: StatementEdit['checks']): string {
  if (checks === 'budget_spent')
    return "Saved. Today's check budget is spent, so the checks run when it resets."
  if (checks === 'waiting') return 'Saved. The checks run again on the next check run.'
  return 'Saved. The checks run again on the new statement.'
}
