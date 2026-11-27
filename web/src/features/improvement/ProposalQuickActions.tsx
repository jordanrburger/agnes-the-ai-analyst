import { Button } from '@keboola/design'
import { proposalTitle } from './proposal-columns'
import type { ProposalSummary } from './types'

export interface ProposalQuickActionsProps {
  proposal: ProposalSummary
  onApprove: (proposal: ProposalSummary) => void
  onReject: (proposal: ProposalSummary) => void
  holdApprove?: boolean
}

export function ProposalQuickActions({
  proposal,
  onApprove,
  onReject,
  holdApprove = false,
}: ProposalQuickActionsProps) {
  const title = proposalTitle(proposal, true)
  if (!proposal.can_decide) return null
  return (
    <>
      {proposal.target_kind !== 'skill' && !holdApprove && (
        <Button
          type="button"
          size="small"
          variant="secondary"
          aria-label={`Approve ${title}`}
          onClick={() => onApprove(proposal)}
        >
          Approve
        </Button>
      )}
      <Button
        type="button"
        size="small"
        variant="secondary"
        aria-label={`Reject ${title}`}
        onClick={() => onReject(proposal)}
      >
        Reject
      </Button>
    </>
  )
}
