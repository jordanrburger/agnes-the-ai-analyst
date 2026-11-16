import { pluralize, relativeAgo, type StripFact } from '../../patterns'
import { money } from './loop-columns'
import type { Pipeline } from './types'

type ReviewWork = NonNullable<Pipeline['review_work']>
type Bucket = ReviewWork['waiting_on_person']

const KIND_WORDS: Record<string, [string, string]> = {
  memory: ['memory proposal', 'memory proposals'],
  semantic_model: ['semantic-layer edit', 'semantic-layer edits'],
  skill: ['skill draft', 'skill drafts'],
}

function openParts(work: ReviewWork): string {
  return Object.entries(work.open_by_kind)
    .filter(([, count]) => count > 0)
    .map(([kind, count]) => {
      const [one, many] = KIND_WORDS[kind] ?? [kind, kind]
      return pluralize(count, one, many)
    })
    .join(', ')
}

function bucketValue(bucket: Bucket, now: Date): string {
  if (bucket.count === 0 || !bucket.oldest_at) return String(bucket.count)
  return `${bucket.count} · oldest ${relativeAgo(bucket.oldest_at, now)}`
}

export function reviewWorkFacts(work: ReviewWork, now: Date = new Date()): StripFact[] {
  const parts = openParts(work)
  const neighbourRecheck: StripFact[] = work.stuck_on_neighbour_recheck
    ? [
        {
          label: 'Stuck: waiting for a neighbour re-check',
          value: bucketValue(work.stuck_on_neighbour_recheck, now),
          hint: "Memory proposals that would be applied automatically but are not yet: a neighbouring item's check was left out of their score because it has not passed reliably with its own item, and that item is re-checked first. After 3 days without a result they wait on a person.",
        },
      ]
    : []
  return [
    {
      label: 'Proposals to review',
      value: work.open,
      hint: `Every proposal still waiting for review, however old: the same number as Waiting on Review.${parts ? ` ${parts}.` : ''}`,
    },
    {
      label: 'Waiting on a person',
      value: bucketValue(work.waiting_on_person, now),
      hint: 'Open proposals only a person can move: their checks finished, they are not checked, or the checks cannot settle them. The age is since the longest-waiting one last changed.',
    },
    {
      label: 'Stuck: waiting for budget',
      value: bucketValue(work.stuck_on_budget, now),
      hint: 'Memory proposals whose checks stopped because the daily check budget ran out. They run again when the budget has room; after 7 days without room they go to a person. If this keeps growing, raise the daily check budget.',
    },
    {
      label: 'Stuck: no checks queued',
      value: bucketValue(work.stuck_unchecked, now),
      hint: 'Memory proposals with no checks and none queued. They are queued once more, then go to a person.',
    },
    ...neighbourRecheck,
  ]
}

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
  const offers = data.question_offers
  const questionOffers: StripFact[] = offers
    ? [
        {
          label: `Questions offered in chat, last ${days} days`,
          value: `${offers.answered} answered of ${offers.asked}`,
          hint: `Open questions offered under a chat answer to someone who may know. ${offers.not_me} said "not me", ${offers.unanswered} left it unanswered.`,
        },
      ]
    : []
  return [
    ...outsideGroups,
    ...questionOffers,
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
    ...(data.review_work
      ? reviewWorkFacts(data.review_work)
      : [
          {
            label: 'Proposals made, still open',
            value: data.proposals_open,
            hint: `Memory proposals created in the last ${days} days that nobody has decided yet.`,
          },
        ]),
    ...(data.reread_evidence
      ? [
          {
            label: `Evidence after re-reads, last ${days} days`,
            value: `${data.reread_evidence.kept} kept, ${data.reread_evidence.withdrawn} withdrawn`,
            hint: 'When a conversation is re-read and a lesson is not found again, its evidence is kept if the quote is still in the conversation and withdrawn otherwise.',
          },
          {
            label: 'Proposals with evidence kept by quote',
            value: data.unbacked_evidence.kept_by_quote ?? 0,
            hint: 'Proposals whose evidence a re-read kept because the quote is still in the conversation. No stored signal backs it, so it is not counted as unbacked.',
          },
        ]
      : []),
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
