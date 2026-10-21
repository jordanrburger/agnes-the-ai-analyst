import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { FactStrip, IndexPage, IndexSection, Note, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  countedShare,
  percent,
  slice,
  TOPIC_COLUMNS,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import {
  EMBEDDINGS_ACTIONS,
  IMPACT_PATH,
  improvementTabs,
} from '../../../features/improvement/paths'
import type { Impact } from '../../../features/improvement/types'
import { TabIntro } from '../../../features/improvement/TabIntro'

const DEFAULT_DAYS = 14

function termSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}
const SUBTITLE =
  'What the improvement loop changed: proposals made and approved, memory checks verified, items delivered, and how chat conversations that used an item went beside comparable ones that did not.'

export const Route = createFileRoute('/admin/improvement/impact')({
  validateSearch: (raw: Record<string, unknown>) => ({ ...windowSearch(raw), ...termSearch(raw) }),
  component: ImpactRoute,
})

function basisNote(impact: Impact): string {
  const { comparison } = impact
  const lead =
    comparison.basis === 'same_topics'
      ? 'Compared with chat conversations in the same topics that used no item'
      : 'No topic grouping is available, so this compares with all chat conversations that used no item'
  const outcome = comparison.unattributed_conversations
    ? `${comparison.unattributed_conversations} conversations, ${percent(comparison.unattributed_success_rate)} succeeded`
    : 'no conversations'
  return `${lead}: ${outcome}. Only chat conversations are counted.`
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

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: <TabIntro text={SUBTITLE} /> }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, IMPACT_PATH)} />}
      views={
        <ViewTabs
          views={windowTabs(IMPACT_PATH, DEFAULT_DAYS, { q: search.q })}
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
                hint: 'Chat conversations only.',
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
      sections={
        <IndexSection
          title="Success by topic"
          query={slice(impact, (d) => d.topics)}
          search={{
            label: 'Search topics',
            placeholder: 'Search topics',
            value: term,
            onChange: (next) =>
              void navigate({
                resetScroll: false,
                search: (prev) => ({ ...prev, q: next === '' ? undefined : next }),
                replace: true,
              }),
            searchText: (row) => row.name,
          }}
          body={{
            columns: TOPIC_COLUMNS,
            rowKey: (row) => String(row.topic_id),
            messages: {
              loading: 'Loading topics',
              nothingFound: 'No topic matches your search.',
              empty:
                data?.comparison.basis === 'same_topics'
                  ? 'No conversation that used an item has a topic yet.'
                  : 'Topics appear here once topic clustering is on.',
              failed: impact.error ? 'Failed to load: ' + impact.error.message : undefined,
            },
          }}
        />
      }
    />
  )
}
