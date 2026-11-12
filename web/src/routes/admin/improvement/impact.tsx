import { createFileRoute, redirect } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { FactStrip, IndexPage, SectionTabs, ViewTabs, type IndexDisplay } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  DEFAULT_LEVEL_GROUPING,
  groupSearch,
  ImpactBasisNote,
  impactFacts,
  LEVEL_GROUPINGS,
  levelEmpty,
  levelRowKey,
  levelRows,
  levelSearchText,
  WorseWithItemsNote,
} from '../../../features/improvement/impact-parts'
import {
  COMPARED_NODE_COLUMNS,
  NODE_COLUMNS,
  slice,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import {
  fiveTabsOn,
  HELPING_ANCHOR,
  IMPACT_PATH,
  improvementTabs,
  REVIEW_GUIDE_MENU,
} from '../../../features/improvement/paths'
import type { LevelImpact } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const DEFAULT_DAYS = 14

function termSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}
const SUBTITLE =
  'What the improvement loop changed: proposals made and approved, memory checks verified, items delivered, and how conversations an item reached went beside ones none reached.'

function validateSearch(raw: Record<string, unknown>) {
  return { ...windowSearch(raw), ...termSearch(raw), ...groupSearch(raw) }
}

export const Route = createFileRoute('/admin/improvement/impact')({
  validateSearch,
  beforeLoad: ({ context, search: routed }) => {
    if (!fiveTabsOn(context.bootstrap)) return
    const search = validateSearch(routed)
    throw redirect({
      to: '/admin/improvement/health',
      search: {
        ...(search.days ? { days: search.days } : {}),
        ...(search.q ? { q: search.q } : {}),
      },
      hash: HELPING_ANCHOR,
      replace: true,
    })
  },
  component: ImpactRoute,
})

function ImpactRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const days = search.days ?? DEFAULT_DAYS
  const term = search.q ?? ''
  const impact = useQuery({
    queryKey: ['improvement', 'impact', days],
    queryFn: () => client.impact(days),
  })
  const data = impact.data
  const grouping = search.group ?? DEFAULT_LEVEL_GROUPING
  const display: IndexDisplay<LevelImpact> = {
    grouping: {
      items: LEVEL_GROUPINGS,
      value: grouping,
      onChange: (next) =>
        void navigate({
          resetScroll: false,
          search: (prev) => ({
            ...prev,
            group: next === DEFAULT_LEVEL_GROUPING ? undefined : next,
          }),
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
      intro={data ? <FactStrip label="Impact" facts={impactFacts(data, days)} /> : null}
      notice={
        data ? (
          <>
            <WorseWithItemsNote impact={data} />
            <ImpactBasisNote impact={data} />
          </>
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
        searchText: levelSearchText,
      }}
      display={display}
      body={{
        columns: data?.honest_numbers ? COMPARED_NODE_COLUMNS : NODE_COLUMNS,
        rowKey: levelRowKey,
        messages: {
          loading: 'Loading topics',
          empty: levelEmpty(data),
          failed: impact.error ? 'Failed to load: ' + impact.error.message : undefined,
        },
      }}
    />
  )
}
