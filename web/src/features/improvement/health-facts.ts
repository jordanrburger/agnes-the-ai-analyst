import type { StripFact } from '../../patterns'
import { money } from './loop-columns'
import type { Pipeline } from './types'

export function signalsTotal(data: Pipeline): number {
  return Object.values(data.signals.by_kind).reduce((sum, n) => sum + n, 0)
}

export function healthFacts(data: Pipeline, days: number): StripFact[] {
  const outsideGroups: StripFact[] = data.authors_outside_listed_groups
    ? [
        {
          label: 'Proposals from people in no listed group',
          value: data.authors_outside_listed_groups,
          hint: 'Open proposals from people in none of the groups that keep their own knowledge. They can reach everyone, so add the person to a group if that is wrong.',
        },
      ]
    : []
  return [
    ...outsideGroups,
    {
      label: `Signals stored, last ${days} days`,
      value: signalsTotal(data),
      hint: `Memory signals stored in the last ${days} days from every source, including notes imported from Keboola Kai.`,
    },
    {
      label: `Stored from conversations, last ${days} days`,
      value: `${data.captures.stored} of ${data.captures.refs}`,
      hint: 'Of the knowledge references found in conversations, how many were stored. The breakdown is under Memory signals from conversations.',
    },
    {
      label: 'Proposals made, still open',
      value: data.proposals_open,
      hint: `Memory proposals created in the last ${days} days that nobody has decided yet.`,
    },
    {
      label: 'Proposals with unbacked evidence',
      value: data.unbacked_evidence.count,
      hint: 'Open proposals whose conversation evidence no stored signal backs. Review them before switching approval to automatic.',
    },
    {
      label: 'Memory checks today',
      value: `${money(data.check_spent_today_usd)} of ${money(data.check_budget_usd)}`,
    },
    {
      label: 'Memory search',
      value: data.embeddings.available ? 'By meaning' : 'Keywords only',
      hint: data.embeddings.available
        ? 'The embeddings add-on is installed, so memory search matches meaning, not just words.'
        : 'Embeddings are unavailable (the add-on is missing or its model failed to load), so memory search matches words only.',
    },
  ]
}
