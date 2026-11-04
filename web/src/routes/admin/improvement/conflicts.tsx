import { createFileRoute, redirect } from '@tanstack/react-router'
import { useQueries, useQuery } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { IndexPage, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  conflictColumns,
  CONFLICT_VIEWS,
  inConflictView,
  type ConflictView,
} from '../../../features/improvement/conflict-columns'
import {
  CONFLICT_FILTER,
  CONFLICTS_PATH,
  fiveTabsOn,
  improvementTabs,
  REVIEW_GUIDE_MENU,
  proposalPath,
} from '../../../features/improvement/paths'
import { proposalSearchText } from '../../../features/improvement/proposal-columns'
import {
  listSearch,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../features/improvement/listState'
import type { ProposalSummary } from '../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const SUBTITLE =
  'Where memory items disagree with each other or with what people said. Open one to choose the statement that wins; the others are retired.'

function validateSearch(raw: Record<string, unknown>): { view?: ConflictView } & ListSearch {
  return { ...listSearch(raw), ...viewSearch(raw) }
}

function viewSearch(raw: Record<string, unknown>): { view?: ConflictView } {
  return raw.view === 'settled' ? { view: 'settled' } : {}
}

export const Route = createFileRoute('/admin/improvement/conflicts')({
  validateSearch,
  beforeLoad: ({ context, search: routed }) => {
    if (!fiveTabsOn(context.bootstrap)) return
    const search = validateSearch(routed)
    throw redirect({
      to: '/admin/improvement',
      search: {
        ...(search.view === 'settled' ? { view: 'applied' as const } : {}),
        ...(search.q ? { q: search.q } : {}),
        f: { ...search.f, ...CONFLICT_FILTER },
      },
      replace: true,
    })
  },
  component: ConflictsRoute,
})

function ConflictsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const view = search.view ?? 'open'
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm } = useListState(search, update)

  const conflicts = useQuery({
    queryKey: ['improvement', 'proposals', 'conflicts'],
    queryFn: () => client.proposals({ target_kind: 'memory', action: ['resolve_conflict'] }),
  })
  const itemIds = useMemo(
    () =>
      [
        ...new Set(
          (conflicts.data ?? []).flatMap((row) => [row.target_id ?? '', ...row.conflict_item_ids]),
        ),
      ].filter(Boolean),
    [conflicts.data],
  )
  const items = useQueries({
    queries: itemIds.map((id) => ({
      queryKey: ['improvement', 'item', id],
      queryFn: () => client.item(id),
      retry: false,
    })),
  })
  const titles = new Map(items.flatMap((q) => (q.data ? [[q.data.id, q.data.title] as const] : [])))
  const rows = conflicts.data?.filter((row) => inConflictView(row, view))
  const open = (row: ProposalSummary) => void navigate({ to: proposalPath(row.id) })

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, CONFLICTS_PATH)} />}
      views={
        <ViewTabs
          views={CONFLICT_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: conflicts.data?.filter((row) => inConflictView(row, v.id)).length,
            href: viewHref(CONFLICTS_PATH, search, v.id === 'open' ? undefined : v.id),
          }))}
          activeId={view}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                view: id === 'settled' ? ('settled' as const) : undefined,
              }),
            })
          }
        />
      }
      search={{
        label: 'Search conflicts',
        placeholder: 'Search conflicts',
        value: term,
        onChange: setTerm,
        searchText: proposalSearchText,
      }}
      query={{
        data: rows,
        isPending: conflicts.isPending,
        isError: conflicts.isError,
        error: conflicts.error,
      }}
      body={{
        columns: conflictColumns(titles),
        rowKey: (row) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading conflicts',
          empty: view === 'open' ? 'No conflict is waiting.' : 'No conflict has been settled yet.',
          failed: conflicts.error ? 'Failed to load: ' + conflicts.error.message : undefined,
        },
      }}
    />
  )
}
