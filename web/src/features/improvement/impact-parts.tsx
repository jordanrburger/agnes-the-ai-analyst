import { Note, type IndexGroup, type IndexGrouping, type StripFact } from '../../patterns'
import { countedShare, percent } from './loop-columns'
import { EMBEDDINGS_ACTIONS } from './paths'
import type { Impact, LevelImpact, NodeLevel } from './types'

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

function basisNote(impact: Impact): string {
  const { comparison } = impact
  const lead =
    comparison.basis === 'same_topics'
      ? 'Compared with conversations in the same Conversation Topics that no item reached'
      : 'No topic grouping is available, so this compares with all conversations no item reached'
  const outcome = comparison.unattributed_conversations
    ? `${comparison.unattributed_conversations} conversations, ${percent(comparison.unattributed_success_rate)} succeeded`
    : 'no conversations'
  return `${lead}: ${outcome}. Not a measure of effect: who a memory item reaches isn't random, so these groups can differ in other ways, and an item reaching a conversation doesn't mean it was used. ${corpusSentence(impact)}`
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

export function impactFacts(impact: Impact, days: number): StripFact[] {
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
