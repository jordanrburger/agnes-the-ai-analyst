import { Button } from '@keboola/design'
import { proposalTitle } from './proposal-columns'
import type { Domain, ProposalSummary } from './types'
import { needsDeciderText } from './who-decides'

export interface ProposalQuickActionsProps {
  proposal: ProposalSummary
  domains: readonly Domain[]
  onApprove: (proposal: ProposalSummary) => void
  onReject: (proposal: ProposalSummary) => void
  statusShown?: boolean
  holdApprove?: boolean
}

export function ProposalQuickActions({
  proposal,
  domains,
  onApprove,
  onReject,
  statusShown = false,
  holdApprove = false,
}: ProposalQuickActionsProps) {
  const title = proposalTitle(proposal, statusShown)
  if (!proposal.can_decide && statusShown) return null
  if (!proposal.can_decide)
    return (
      <span>
        {proposal.who_decides ? needsDeciderText(proposal.who_decides, domains) : 'Needs an admin'}
      </span>
    )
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
