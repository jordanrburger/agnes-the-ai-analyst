import { AppLink, Note, type IndexGroup, type IndexGrouping, type StripFact } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { hrefFor } from '../admin-session-analysis/search'
import { MIN_RATE_COUNT, rateText } from '../admin-session-analysis/format'
import { FINDING_KIND_LABELS, findingSummary } from './finding-columns'
import { countedShare, percent } from './loop-columns'
import { EMBEDDINGS_ACTIONS, itemPath } from './paths'
import type { Impact, LevelImpact, NodeLevel, TopicFinding } from './types'

const LEVELS: { level: NodeLevel; label: string }[] = [
  { level: 'theme', label: 'Conversation Themes' },
  { level: 'category', label: 'Conversation Categories' },
  { level: 'topic', label: 'Conversation Topics' },
]

export function levelRows(impact: Impact): LevelImpact[] {
  return [
    ...impact.themes.map((row) => ({ ...row, level: 'theme' as const })),
    ...impact.categories.map((row) => ({ ...row, level: 'category' as const })),
    ...impact.topics.map((row) => ({ ...row, level: 'topic' as const })),
  ]
}

const LEVEL_LABEL: Record<NodeLevel, string> = Object.fromEntries(
  LEVELS.map(({ level, label }) => [level, label]),
) as Record<NodeLevel, string>

export const LEVEL_GROUPINGS: readonly IndexGrouping<LevelImpact>[] = [
  {
    id: 'level',
    label: 'Level',
    groupOf: (row) => LEVEL_LABEL[row.level],
    order: LEVELS.map(({ label }) => label),
  },
  { id: 'none', label: 'None' },
]
export const DEFAULT_LEVEL_GROUPING = 'level'

export function groupSearch(raw: Record<string, unknown>): { group?: string } {
  return LEVEL_GROUPINGS.some((g) => g.id === raw.group && g.id !== DEFAULT_LEVEL_GROUPING)
    ? { group: raw.group as string }
    : {}
}

export function levelGroups(rows: LevelImpact[]): IndexGroup<LevelImpact>[] {
  return LEVELS.map(({ level, label }) => ({
    key: level,
    label,
    rows: rows.filter((row) => row.level === level),
  })).filter((group) => group.rows.length > 0)
}

export function levelRowKey(row: LevelImpact): string {
  return `${row.level}:${row.node_id}`
}

export function levelSearchText(row: LevelImpact): string {
  return row.name ?? ''
}

export function levelEmpty(impact: Impact | undefined): string {
  return impact?.comparison.basis === 'same_topics'
    ? 'No conversation an item reached has a Conversation Topic yet.'
    : 'Topics appear here once topic clustering is on.'
}

function corpusSentence(impact: Impact): string {
  const pending = impact.corpora.filter((c) => !c.attributable && c.conversations > 0)
  if (!pending.length) return 'Chat and analyst conversations are both counted.'
  return pending
    .map(
      (c) =>
        `${c.corpus === 'analyst' ? 'Analyst' : 'Chat'} conversations (${c.conversations}) are not attributable yet: no usage was recorded for them in this window, so they are left out.`,
    )
    .join(' ')
}

function attributedHint(impact: Impact): string {
  return impact.corpora
    .map((c) =>
      c.attributable
        ? `${c.corpus === 'analyst' ? 'Analyst' : 'Chat'}: ${c.conversations_attributed} of ${c.conversations}.`
        : `${c.corpus === 'analyst' ? 'Analyst' : 'Chat'}: not attributable yet.`,
    )
    .join(' ')
}

function succeededText(impact: Impact, total: number, rate: number | null | undefined): string {
  if (!impact.honest_numbers || total >= MIN_RATE_COUNT) return percent(rate)
  return String(Math.round((rate ?? 0) * total))
}

function basisNote(impact: Impact): string {
  const { comparison } = impact
  const lead =
    comparison.basis === 'same_topics'
      ? 'Compared with conversations in the same Conversation Topics that no item reached'
      : 'No topic grouping is available, so this compares with all conversations no item reached'
  const outcome = comparison.unattributed_conversations
    ? `${comparison.unattributed_conversations} conversations, ${succeededText(impact, comparison.unattributed_conversations, comparison.unattributed_success_rate)} succeeded`
    : 'no conversations'
  const minimum = impact.honest_numbers
    ? ` Rates show only where both groups have at least ${MIN_RATE_COUNT} conversations; with fewer, a row shows counts, too few to compare.`
    : ''
  const scope = impact.interactive_only
    ? ' Only conversations a person started are counted on both sides; scheduled, delegated and API runs and notification feeds are left out.'
    : ''
  return `${lead}: ${outcome}.${scope} Not a measure of effect: who a memory item reaches isn't random, so these groups can differ in other ways, and an item reaching a conversation doesn't mean it was used.${minimum} ${corpusSentence(impact)}`
}

export function ImpactBasisNote({
  impact,
  fixShown = false,
}: {
  impact: Impact
  fixShown?: boolean
}) {
  return (
    <Note
      tone="neutral"
      actions={
        impact.comparison.basis === 'all_conversations' && !fixShown
          ? EMBEDDINGS_ACTIONS
          : undefined
      }
    >
      {basisNote(impact)}
    </Note>
  )
}

function reachedValue(impact: Impact): string {
  const reached = impact.conversations_attributed
  if (!reached) return 'None yet'
  return `${reached} (${succeededText(impact, reached, impact.attributed_success_rate)} succeeded)`
}

function honestFacts(impact: Impact, days: number): StripFact[] {
  const autoDecided = impact.proposals_applied_auto + impact.proposals_rejected_auto
  return [
    {
      label: 'Memory proposals made',
      value: impact.proposals_created,
      hint: `Proposals the improvement agent made in the last ${days} days.`,
    },
    {
      label: 'Approved by a reviewer',
      value: countedShare(
        impact.proposals_applied - impact.proposals_applied_auto,
        impact.proposals_decided - autoDecided,
        'decided by a reviewer',
        'None decided by a reviewer yet',
      ),
      hint: `Of the proposals made in the last ${days} days that a person decided, how many they approved.`,
    },
    {
      label: 'Decided automatically',
      value: autoDecided
        ? `${impact.proposals_applied_auto} approved, ${impact.proposals_rejected_auto} closed`
        : 'None',
      hint: 'Approved by the approval policy with no reviewer, or closed as already known or because their evidence was withdrawn.',
    },
    {
      label: 'Passed their checks',
      value: countedShare(
        impact.proposals_verified,
        impact.proposals_checked,
        'checked',
        'None checked yet',
      ),
      hint: `Of the proposals made in the last ${days} days whose memory checks finished, how many showed a clear lift.`,
    },
    {
      label: 'Items that reached a conversation',
      value: impact.items_reached,
      hint: 'Distinct memory items delivered to, returned by a search in, or cited in the conversations an item reached. Personal notes are private and not counted.',
    },
    {
      label: 'Conversations an item reached',
      hint: attributedHint(impact),
      value: reachedValue(impact),
    },
  ]
}

const LEVEL_NAME: Record<NodeLevel, string> = {
  theme: 'Conversation Theme',
  category: 'Conversation Category',
  topic: 'Conversation Topic',
}

function WorseRow({ row }: { row: LevelImpact }) {
  const items = row.items ?? []
  const more = (row.items_total ?? 0) - items.length
  return (
    <p>
      <strong>{row.name ?? 'Not named yet'}</strong> ({LEVEL_NAME[row.level]}): conversations an
      item reached succeeded {rateText(row.attributed_succeeded, row.attributed)}, against{' '}
      {rateText(row.unattributed_succeeded, row.unattributed)} in the same Topics that none reached.
      {(row.findings ?? []).map((finding) => (
        <span key={finding.id}>
          {' '}
          <AppLink href={hrefFor({ node: finding.node_id })}>
            {finding.node_id === row.node_id ? 'Topic Finding' : 'Topic Finding on its Category'}:{' '}
            {FINDING_KIND_LABELS[finding.kind as TopicFinding['kind']] ?? finding.kind}
          </AppLink>
          ,{' '}
          {findingSummary({
            kind: finding.kind as TopicFinding['kind'],
            metrics: finding.metrics,
            qualification: null,
          })}
          .
        </span>
      ))}
      {items.length ? (
        <>
          {' '}
          Items that reached it:{' '}
          {items.map((item, index) => (
            <span key={item.id}>
              {index ? ', ' : ''}
              <AppLink href={itemPath(item.id)}>{item.title}</AppLink>
            </span>
          ))}
          {more > 0 ? ` and ${more} more` : ''}.
        </>
      ) : null}
    </p>
  )
}

export function worseRows(impact: Impact): LevelImpact[] {
  return impact.honest_numbers ? levelRows(impact).filter((row) => row.worse_with_items) : []
}

export function WorseWithItemsNote({ impact }: { impact: Impact }) {
  const rows = worseRows(impact)
  if (!rows.length) return null
  return (
    <Note
      tone="warn"
      heading={`Conversations an item reached did worse in ${pluralize(rows.length, 'place', 'places')}`}
    >
      {rows.map((row) => (
        <WorseRow key={`${row.level}:${row.node_id}`} row={row} />
      ))}
      <p>
        Not a measure of effect: who an item reaches isn't random. Read the finding and the items to
        see whether one of them is wrong, out of date or answers a different question.
      </p>
    </Note>
  )
}

export function impactFacts(impact: Impact, days: number): StripFact[] {
  if (impact.honest_numbers) return honestFacts(impact, days)
  return [
    {
      label: 'Memory proposals made',
      value: impact.proposals_created,
      hint: `Proposals the improvement agent made in the last ${days} days.`,
    },
    {
      label: 'Approved',
      value: countedShare(
        impact.proposals_applied,
        impact.proposals_decided,
        'decided',
        'None decided yet',
      ),
      hint: `Of the proposals made in the last ${days} days that someone has decided, how many were approved.`,
    },
    {
      label: 'Passed their checks',
      value: countedShare(
        impact.proposals_verified,
        impact.proposals_checked,
        'checked',
        'None checked yet',
      ),
      hint: `Of the proposals made in the last ${days} days whose memory checks finished, how many showed a clear lift.`,
    },
    {
      label: 'Items that reached a conversation',
      value: impact.items_delivered,
      hint: `Distinct corporate memory items given to at least one conversation in the last ${days} days.`,
    },
    {
      label: 'Conversations an item reached',
      hint: attributedHint(impact),
      value: impact.conversations_attributed
        ? `${impact.conversations_attributed} (${percent(impact.attributed_success_rate)} succeeded)`
        : 'None yet',
    },
  ]
}
