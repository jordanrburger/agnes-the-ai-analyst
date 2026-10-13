import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { FactStrip, IndexPage, IndexSection, Note, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  percent,
  slice,
  TOPIC_COLUMNS,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import { IMPACT_PATH, improvementTabs } from '../../../features/improvement/paths'
import type { Impact } from '../../../features/improvement/types'

const DEFAULT_DAYS = 14

function termSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}
const SUBTITLE =
  'What the improvement loop changed: proposals made and approved, how many memory checks verified, items delivered, and how chat conversations that used an item went beside comparable ones that did not.'

export const Route = createFileRoute('/admin/improvement/impact')({
  validateSearch: (raw: Record<string, unknown>) => ({ ...windowSearch(raw), ...termSearch(raw) }),
  component: ImpactRoute,
})

function basisNote(impact: Impact): string {
  const { comparison } = impact
  const lead =
    comparison.basis === 'same_topics'
      ? 'Compared with chat conversations in the same topics that used no item'
      : 'Topic clustering is off, so this compares with all chat conversations that used no item'
  return `${lead}: ${comparison.unattributed_conversations} conversations, ${percent(comparison.unattributed_success_rate)} succeeded. Only chat conversations are counted.`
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
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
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
              { label: 'Proposals created', value: data.proposals_created },
              { label: 'Share approved', value: percent(data.share_approved) },
              { label: 'Share verified', value: percent(data.share_verified) },
              { label: 'Items delivered', value: data.items_delivered },
              {
                label: 'Conversations that used an item',
                value: `${data.conversations_attributed} (${percent(data.attributed_success_rate)} succeeded)`,
              },
            ]}
          />
        ) : null
      }
      notice={data ? <Note tone="neutral">{basisNote(data)}</Note> : null}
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
