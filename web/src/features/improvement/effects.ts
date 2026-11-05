import type { DecisionBody, ProposalSummary } from './types'

type Effects = NonNullable<ProposalSummary['effects']>
type RetiredItem = Effects['retires'][number]
type WithEffects = Pick<ProposalSummary, 'effects'>
type EditableProposal = Pick<ProposalSummary, 'effects' | 'statement' | 'target_kind'> &
  Partial<Pick<ProposalSummary, 'action'>>

export const HIDDEN_ITEM = 'an item outside your domains'

const words = (text: string): string => text.split(/\s+/).filter(Boolean).join(' ')

const retiredName = (item: RetiredItem): string => (item.title ? `“${item.title}”` : HIDDEN_ITEM)

export const showsEffects = (proposal: WithEffects): boolean => proposal.effects != null

export const itemsRetired = (proposal: WithEffects): RetiredItem[] =>
  (proposal.effects?.retires ?? []).filter((item) => item.active)

export const retiresText = (proposal: WithEffects): string | null => {
  const items = itemsRetired(proposal)
  return items.length > 0 ? items.map(retiredName).join(', ') : null
}

export const retiresAcross = (proposals: readonly WithEffects[]): string | null => {
  const names = proposals.flatMap((proposal) => itemsRetired(proposal).map(retiredName))
  return names.length > 0 ? [...new Set(names)].join(', ') : null
}

export const skipsChecks = (proposal: EditableProposal, statement: string): boolean =>
  showsEffects(proposal) &&
  proposal.target_kind === 'memory' &&
  words(proposal.statement) !== words(statement)

export const approvedText = (proposal: EditableProposal, body: DecisionBody): string => {
  if (proposal.action === 'retire') return 'Retired. Agents stop using it.'
  const lead =
    body.statement != null && skipsChecks(proposal, body.statement)
      ? 'Approved without checks: the item is Not verified.'
      : 'Approved and applied.'
  const retired = retiresText(proposal)
  return retired ? `${lead} Retired: ${retired}.` : lead
}

export const movedToMemory = (proposal: WithEffects): boolean =>
  proposal.effects?.moved_to_memory === true
