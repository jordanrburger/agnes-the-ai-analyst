import { pluralize } from '../../patterns/pluralize'
import type { ProposalSummary } from './types'

type HintFacts = Pick<
  ProposalSummary,
  | 'audience_hint'
  | 'evidence_people'
  | 'team_hint_group'
  | 'team_hint_choices'
  | 'single_person_org_wide'
>

const HINT_LABELS: Record<string, string> = {
  'org-wide': 'Hint: everyone',
  team: 'Hint: one team',
  personal: 'Hint: personal',
}

export function audienceHintText(proposal: HintFacts): string {
  const hint = proposal.audience_hint
    ? (HINT_LABELS[proposal.audience_hint] ?? `Hint: ${proposal.audience_hint}`)
    : ''
  const people = proposal.evidence_people ?? 0
  return [hint, people > 0 ? pluralize(people, 'person', 'people') : ''].filter(Boolean).join(' · ')
}

export function teamHintText(proposal: HintFacts): string {
  const group = proposal.team_hint_group
  if (group?.reason) return `Kept to ${group.name}: hinted as one team's knowledge, ${group.reason}`
  if (group) return `Kept to ${group.name}: hinted as one team's knowledge`
  const choices = proposal.team_hint_choices ?? []
  if (choices.length > 0)
    return `Needs a choice of group: hinted as one team's knowledge, and the author is in ${choices.map((choice) => choice.name).join(', ')}`
  return ''
}

export const SINGLE_PERSON_LABEL = 'One person · reaches everyone'
