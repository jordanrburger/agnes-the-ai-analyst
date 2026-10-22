import type { Item, ProposalSummary } from './types'

type ProposalTarget = Pick<ProposalSummary, 'action' | 'target_kind'>
type CurrentItem = Pick<Item, 'status'> | null

const REVISING_ACTIONS = ['update', 'resolve_conflict']

export const targetRetired = (proposal: ProposalTarget, current: CurrentItem): boolean =>
  proposal.target_kind === 'memory' && current !== null && current.status !== 'active'

export const approvalAddsNewItem = (proposal: ProposalTarget, current: CurrentItem): boolean =>
  targetRetired(proposal, current) && REVISING_ACTIONS.includes(proposal.action)

export const retiredTargetApproveLabel = (
  proposal: ProposalTarget,
  current: CurrentItem,
): string | undefined => (approvalAddsNewItem(proposal, current) ? 'Add as a new item' : undefined)

export const retiredTargetAdvice = (proposal: ProposalTarget, current: CurrentItem): string => {
  if (!approvalAddsNewItem(proposal, current))
    return 'Approving closes this proposal and leaves the item as it is.'
  if (proposal.action === 'resolve_conflict')
    return 'Adding it as a new item makes the proposed statement live and still retires the other items it names.'
  return 'Adding it as a new item makes the proposed statement live.'
}
