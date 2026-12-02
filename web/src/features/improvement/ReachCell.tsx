import { AppLink } from '../../patterns'
import type { SharedWith } from './format'
import { useCanOpenAccess } from './access'
import { accessPath } from './format'
import { describeReach } from './reach'
import type { Domain, ProposalSummary } from './types'

export function ReachCell({
  shared,
  domains,
  retired = false,
  showReason = true,
}: {
  shared: SharedWith
  domains: readonly Domain[]
  retired?: boolean
  showReason?: boolean
}) {
  const reach = describeReach(shared, domains, retired, useCanOpenAccess())
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:break-words">{reach.text}</span>
      {showReason && reach.reason && (
        <span className="tw:text-xs tw:opacity-70">{reach.reason}</span>
      )}
      {showReason && reach.fixDomainId && (
        <span className="tw:text-xs">
          <AppLink href={accessPath(reach.fixDomainId)}>Open Access</AppLink>
        </span>
      )}
    </span>
  )
}

type SuggestedFacts = Pick<ProposalSummary, 'suggested_scope' | 'scope' | 'can_decide'>

export function personReach(proposal: SuggestedFacts): string | null {
  const suggested = proposal.suggested_scope
  if (!suggested || (!proposal.can_decide && proposal.scope !== suggested.scope)) return null
  return `Only ${suggested.name ?? 'one person'}`
}

export function ProposalReachCell({
  proposal,
  domains,
  showReason = true,
}: {
  proposal: ProposalSummary
  domains: readonly Domain[]
  showReason?: boolean
}) {
  const person = personReach(proposal)
  if (person === null)
    return <ReachCell shared={proposal.shared_with} domains={domains} showReason={showReason} />
  return (
    <span className="tw:flex tw:flex-col tw:gap-1">
      <span className="tw:break-words">{person}</span>
      {showReason && proposal.scope !== proposal.suggested_scope?.scope && (
        <span className="tw:text-xs tw:opacity-70">You can widen it when you approve.</span>
      )}
    </span>
  )
}
