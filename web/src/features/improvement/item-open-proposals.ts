import type { ItemOpenProposal } from './types'

export const disputingProposal = (
  proposals: readonly ItemOpenProposal[],
): ItemOpenProposal | undefined =>
  proposals.find((proposal) => proposal.action === 'resolve_conflict') ??
  proposals.find((proposal) => proposal.role === 'conflict')

export const retireConsequence = (proposal: ItemOpenProposal): string => {
  if (proposal.role === 'conflict') return 'Stays in Review and can be decided as before.'
  if (proposal.action === 'retire') return 'Closes as approved, since retiring is what it asks for.'
  return 'Stays in Review, where it can be added as a new item.'
}
