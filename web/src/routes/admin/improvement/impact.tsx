import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import {
  FactStrip,
  IndexPage,
  Note,
  SectionTabs,
  ViewTabs,
  type IndexDisplay,
  type IndexGrouping,
} from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  countedShare,
  percent,
  NODE_COLUMNS,
  slice,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import {
  EMBEDDINGS_ACTIONS,
  IMPACT_PATH,
  improvementTabs,
  REVIEW_GUIDE_MENU,
} from '../../../features/improvement/paths'
import type { Impact, LevelImpact, NodeLevel } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const DEFAULT_DAYS = 14

function termSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}
const SUBTITLE =
  'What the improvement loop changed: proposals made and approved, memory checks verified, items delivered, and how conversations that used an item went beside comparable ones that did not.'

const LEVELS: { level: NodeLevel; label: string }[] = [
  { level: 'theme', label: 'Conversation Themes' },
  { level: 'category', label: 'Conversation Categories' },
  { level: 'topic', label: 'Conversation Topics' },
]

function levelRows(impact: Impact): LevelImpact[] {
  return [
    ...impact.themes.map((row) => ({ ...row, level: 'theme' as const })),
    ...impact.categories.map((row) => ({ ...row, level: 'category' as const })),
    ...impact.topics.map((row) => ({ ...row, level: 'topic' as const })),
  ]
}

const LEVEL_LABEL: Record<NodeLevel, string> = Object.fromEntries(
  LEVELS.map(({ level, label }) => [level, label]),
) as Record<NodeLevel, string>

const GROUPINGS: readonly IndexGrouping<LevelImpact>[] = [
  {
    id: 'level',
    label: 'Level',
    groupOf: (row) => LEVEL_LABEL[row.level],
    order: LEVELS.map(({ label }) => label),
  },
  { id: 'none', label: 'None' },
]
const DEFAULT_GROUPING = 'level'

function groupSearch(raw: Record<string, unknown>): { group?: string } {
  return GROUPINGS.some((g) => g.id === raw.group && g.id !== DEFAULT_GROUPING)
    ? { group: raw.group as string }
    : {}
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

export const Route = createFileRoute('/admin/improvement/impact')({
  validateSearch: (raw: Record<string, unknown>) => ({
    ...windowSearch(raw),
    ...termSearch(raw),
    ...groupSearch(raw),
  }),
  component: ImpactRoute,
})

function basisNote(impact: Impact): string {
  const { comparison } = impact
  const lead =
    comparison.basis === 'same_topics'
      ? 'Compared with conversations in the same Conversation Topics that used no item'
      : 'No topic grouping is available, so this compares with all conversations that used no item'
  const outcome = comparison.unattributed_conversations
    ? `${comparison.unattributed_conversations} conversations, ${percent(comparison.unattributed_success_rate)} succeeded`
    : 'no conversations'
  return `${lead}: ${outcome}. ${corpusSentence(impact)}`
}

function ImpactRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const days = search.days ?? DEFAULT_DAYS
  const term = search.q ?? ''
  const impact = useQuery({
    queryKey: ['improvement', 'impact', days],
    queryFn: () => client.impact(days),
  })
  const data = impact.data
  const grouping = search.group ?? DEFAULT_GROUPING
  const display: IndexDisplay<LevelImpact> = {
    grouping: {
      items: GROUPINGS,
      value: grouping,
      onChange: (next) =>
        void navigate({
          resetScroll: false,
          search: (prev) => ({ ...prev, group: next === DEFAULT_GROUPING ? undefined : next }),
        }),
    },
    changed: search.group !== undefined,
    onReset: () =>
      void navigate({ resetScroll: false, search: (prev) => ({ ...prev, group: undefined }) }),
  }

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, IMPACT_PATH)} />}
      views={
        <ViewTabs
          views={windowTabs(IMPACT_PATH, DEFAULT_DAYS, { q: search.q, group: search.group })}
          activeId={String(days)}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                days: Number(id) === DEFAULT_DAYS ? undefined : Number(id),
              }),
            })
          }
        />
      }
      intro={
        data ? (
          <FactStrip
            label="Impact"
            facts={[
              {
                label: 'Memory proposals made',
                value: data.proposals_created,
                hint: `Proposals the improvement agent made in the last ${days} days.`,
              },
              {
                label: 'Approved',
                value: countedShare(
                  data.proposals_applied,
                  data.proposals_decided,
                  'decided',
                  'None decided yet',
                ),
                hint: `Of the proposals made in the last ${days} days that someone has decided, how many were approved.`,
              },
              {
                label: 'Passed their checks',
                value: countedShare(
                  data.proposals_verified,
                  data.proposals_checked,
                  'checked',
                  'None checked yet',
                ),
                hint: `Of the proposals made in the last ${days} days whose memory checks finished, how many showed a clear lift.`,
              },
              {
                label: 'Items that reached a conversation',
                value: data.items_delivered,
                hint: `Distinct corporate memory items given to at least one conversation in the last ${days} days.`,
              },
              {
                label: 'Conversations that used an item',
                hint: attributedHint(data),
                value: data.conversations_attributed
                  ? `${data.conversations_attributed} (${percent(data.attributed_success_rate)} succeeded)`
                  : 'None yet',
              },
            ]}
          />
        ) : null
      }
      notice={
        data ? (
          <Note
            tone="neutral"
            actions={data.comparison.basis === 'all_conversations' ? EMBEDDINGS_ACTIONS : undefined}
          >
            {basisNote(data)}
          </Note>
        ) : null
      }
      query={slice(impact, levelRows)}
      search={{
        label: 'Search themes, categories and topics',
        placeholder: 'Search themes, categories and topics',
        value: term,
        onChange: (next) =>
          void navigate({
            resetScroll: false,
            search: (prev) => ({ ...prev, q: next === '' ? undefined : next }),
            replace: true,
          }),
        searchText: (row) => row.name ?? '',
      }}
      display={display}
      body={{
        columns: NODE_COLUMNS,
        rowKey: (row) => `${row.level}:${row.node_id}`,
        messages: {
          loading: 'Loading topics',
          empty:
            data?.comparison.basis === 'same_topics'
              ? 'No conversation that used an item has a Conversation Topic yet.'
              : 'Topics appear here once topic clustering is on.',
          failed: impact.error ? 'Failed to load: ' + impact.error.message : undefined,
        },
      }}
    />
  )
}
