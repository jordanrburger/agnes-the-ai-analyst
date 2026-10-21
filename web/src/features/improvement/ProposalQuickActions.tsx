import { Button } from '@keboola/design'
import { InfoTip } from '../../patterns'
import { proposalTitle } from './proposal-columns'
import type { ProposalSummary } from './types'

export interface ProposalQuickActionsProps {
  proposal: ProposalSummary
  onApprove: (proposal: ProposalSummary) => void
  onReject: (proposal: ProposalSummary) => void
}

export function ProposalQuickActions({ proposal, onApprove, onReject }: ProposalQuickActionsProps) {
  const title = proposalTitle(proposal)
  if (!proposal.can_decide)
    return (
      <InfoTip label={`Why you cannot decide ${title}`}>
        Only an admin, or a curator of every domain this proposal names, can decide it.
      </InfoTip>
    )
  return (
    <>
      {proposal.target_kind !== 'skill' && (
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
