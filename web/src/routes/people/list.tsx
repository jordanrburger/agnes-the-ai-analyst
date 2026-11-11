import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { stringifySearch } from '../../searchParams'
import { useMemo } from 'react'
import { IndexPage, ViewTabs, type FacetSelection } from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { PEOPLE_PAGE, peopleApi, peopleKey, unitsKey } from '../../features/people/api'
import {
  ACCOUNTS_ONLY,
  AccountsOnlyNote,
  PEOPLE_SUBTITLE,
  emptyMessage,
  emptyAdminAction,
  peopleFacets,
  PEOPLE_VIEWS,
  peopleViewHref,
  viewCount,
  type PeopleSearch,
} from '../../features/people/PeopleIndex'
import { peopleColumns, rowHref } from '../../features/people/PeopleTable'
import { PEOPLE_LIST_PATH, PeopleTabs } from '../../features/people/PeopleTabs'
import { personHref, type PeopleSearchRow } from '../../features/people/model'

const VIEWS = ['my_unit', 'leads', 'agents'] as const

function validateSearch(raw: Record<string, unknown>): PeopleSearch {
  const view = VIEWS.find((value) => value === raw.view)
  const text = (value: unknown) =>
    typeof value === 'string' && value.trim() !== '' ? value : undefined
  const agents = raw.agents === true || raw.agents === 'true' || raw.agents === '1'
  return {
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(view && { view }),
    ...(text(raw.unit) && { unit: text(raw.unit) }),
    ...(agents && { agents: true }),
  }
}

export const Route = createFileRoute('/people/list')({
  validateSearch,
  component: PeopleRoute,
})

function PeopleRoute() {
  const { bootstrap } = Route.useRouteContext()
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const navigate = Route.useNavigate()
  const { term, setTerm } = useUrlSearchTerm()
  const isAdmin = bootstrap.user.is_admin

  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const query = {
    q: search.q,
    view: search.view,
    unit: search.unit,
    includeAgents: search.agents === true || search.view === 'agents',
  }
  const list = useInfiniteQuery({
    queryKey: peopleKey(query),
    queryFn: ({ pageParam }) => peopleApi.search({ ...query, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last) =>
      last.offset + last.items.length < last.total ? last.offset + PEOPLE_PAGE : undefined,
  })
  const first = list.data?.pages[0]
  const directoryEmpty = first?.directory_empty === true
  const unavailable = first?.view_unavailable ?? null
  const rows = useMemo<PeopleSearchRow[] | undefined>(
    () => list.data?.pages.flatMap((page) => page.items),
    [list.data],
  )
  const nobody =
    directoryEmpty && rows?.length === 0 && !search.q && !search.unit && search.agents !== true
  const facets = peopleFacets(units.data?.units ?? [], search)
  const back = PEOPLE_LIST_PATH + stringifySearch(search)
  const open = (row: PeopleSearchRow) => void navigate({ href: rowHref(row, back) })
  const setSelection = (next: FacetSelection) =>
    void navigate({
      resetScroll: false,
      replace: true,
      search: (prev) => ({
        ...prev,
        unit: next.unit?.[0] ?? undefined,
        agents: (next.agents ?? []).length > 0 ? true : undefined,
      }),
    })

  return (
    <IndexPage
      header={{
        title: 'People',
        subtitle: directoryEmpty && !isAdmin && !nobody ? ACCOUNTS_ONLY : PEOPLE_SUBTITLE,
        count: nobody ? undefined : 'auto',
      }}
      tabs={<PeopleTabs active="people" />}
      secondaryAction={
        bootstrap.user.email
          ? { label: 'My card', href: personHref(bootstrap.user.email) }
          : undefined
      }
      notice={directoryEmpty && isAdmin && !nobody ? <AccountsOnlyNote /> : undefined}
      views={
        directoryEmpty ? undefined : (
          <ViewTabs
            views={PEOPLE_VIEWS.map((view) => ({
              id: view.id,
              label: view.label,
              href: peopleViewHref(search, view.id),
              count: viewCount(first?.view_counts, view.id),
            }))}
            activeId={search.view ?? 'everyone'}
            onSelect={(id) =>
              void navigate({
                resetScroll: false,
                search: (prev) => ({
                  ...prev,
                  view: VIEWS.find((value) => value === id),
                }),
              })
            }
          />
        )
      }
      chrome={nobody ? 'none' : undefined}
      search={{
        label: 'Search people',
        placeholder: 'Search by name, title, unit or responsibility',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      facets={{
        label: 'Filter people',
        list: facets.list,
        selection: facets.selection,
        onChange: setSelection,
      }}
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
        refetch: () => void list.refetch(),
        total: nobody ? undefined : first?.total,
        truncated: list.hasNextPage,
        more: list.hasNextPage
          ? {
              busy: list.isFetchingNextPage,
              auto: false,
              error: list.isFetchNextPageError,
              onLoad: () => void list.fetchNextPage(),
            }
          : undefined,
      }}
      body={{
        columns: peopleColumns(back),
        rowKey: (row: PeopleSearchRow) => `${row.kind}:${row.key}`,
        onRowActivate: open,
        sharedCells: true,
        emptyAction: directoryEmpty && isAdmin ? emptyAdminAction() : undefined,
        messages: {
          loading: 'Loading people…',
          empty: emptyMessage({ directoryEmpty, unavailable }),
          nothingFound: 'Nobody matches.',
          failed: 'People could not be loaded.',
        },
      }}
    />
  )
}
