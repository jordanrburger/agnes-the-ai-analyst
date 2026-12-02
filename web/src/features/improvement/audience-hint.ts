import { pluralize } from '../../patterns/pluralize'
import type { ProposalSummary } from './types'

type HintFacts = Pick<
  ProposalSummary,
  | 'audience_hint'
  | 'evidence_people'
  | 'evidence_conversations'
  | 'team_hint_group'
  | 'team_hint_choices'
  | 'single_person_org_wide'
>

function fromText(proposal: HintFacts): string {
  const people = pluralize(proposal.evidence_people ?? 0, 'person', 'people')
  const conversations = proposal.evidence_conversations ?? 0
  return conversations > 0
    ? `From ${people} in ${pluralize(conversations, 'conversation')}`
    : `From ${people}`
}

export function reachNote(proposal: HintFacts): string | null {
  const group = proposal.team_hint_group
  if (group)
    return group.reason
      ? `Kept to ${group.name}, as one team's knowledge: ${group.reason}`
      : `Kept to ${group.name}, as one team's knowledge`
  const choices = proposal.team_hint_choices ?? []
  if (choices.length > 0)
    return `One team's knowledge: pick ${choices.map((choice) => choice.name).join(' or ')}`
  if (proposal.single_person_org_wide) return fromText(proposal)
  if (proposal.audience_hint === 'personal') return 'Taught as one person’s own knowledge'
  return null
}
