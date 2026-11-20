import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useMemo } from 'react'
import {
  ViewTabs,
  type FacetSelection,
  type IndexPageBase,
  type IndexPageSingle,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { peopleApi, peopleKey, searchAll, SEARCH_EVERY_BOUND, unitsKey } from './api'
import {
  ACCOUNTS_ONLY,
  AccountsOnlyNote,
  PEOPLE_SUBTITLE,
  emptyMessage,
  emptyAdminAction,
  peopleFacets,
  PEOPLE_VIEWS,
  peopleGroupHref,
  viewCount,
} from './PeopleIndex'
import { peopleColumns } from './PeopleTable'
import { PeopleTabs } from './PeopleTabs'
import { listHelp, viewHint } from './viewHelp'
import { GROUPS_PATH, personHref, unitParam, type PeopleSearchRow } from './model'
import {
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_GROUPS,
  agentPanelHref,
  agentsShown,
  peopleHref,
  personPanelHref,
  unitPanelHref,
  type PeopleSearch,
} from './peopleView'
import { usePeopleAside } from './PersonPanel'

export function usePeopleListPage({
  search,
  email,
  isAdmin,
  enabled,
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
  enabled: boolean
}): IndexPageBase & IndexPageSingle<PeopleSearchRow> {
  const navigate = useNavigate()
  const { term, setTerm } = useUrlSearchTerm('q', enabled)

  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units, enabled })
  const outside = search.unit === NOT_IN_DIRECTORY_PARAM
  const query = {
    q: search.q,
    view:
      search.group === 'needs_fixing' || search.group === 'access_group' ? undefined : search.group,
    unit: outside ? undefined : search.unit,
    includeAgents: agentsShown(search) || search.group === 'agents' || search.group === 'coverage',
  }
  const everyone = useQuery({
    queryKey: [...peopleKey({ q: search.q }), 'outside', SEARCH_EVERY_BOUND],
    enabled: enabled && outside,
    queryFn: () => searchAll({ q: search.q }, SEARCH_EVERY_BOUND),
  })
  const list = useInfiniteQuery({
    queryKey: peopleKey(query),
    enabled: enabled && !outside,
    queryFn: ({ pageParam }) => peopleApi.search({ ...query, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? last.next_cursor : undefined),
  })
  const first = list.data?.pages[0]
  const directoryEmpty = first?.directory_empty === true
  const unavailable = first?.view_unavailable ?? null
  const rows = useMemo<PeopleSearchRow[] | undefined>(
    () =>
      outside
        ? everyone.data?.items.filter((row) => row.kind === 'person' && !row.in_directory)
        : list.data?.pages.flatMap((page) => page.data),
    [list.data, everyone.data, outside],
  )
  const source = outside ? everyone : list
  const cut = outside && (everyone.data?.more ?? 0) > 0
  const nobody =
    directoryEmpty && rows?.length === 0 && !search.q && !search.unit && !agentsShown(search)
  const facets = peopleFacets(units.data?.units ?? [], search)
  const panelOf = (row: PeopleSearchRow) =>
    row.kind === 'person'
      ? personPanelHref(search, 'list', row.email ?? row.key)
      : agentPanelHref(search, 'list', row.key)
  const open = (row: PeopleSearchRow) => void navigate({ href: panelOf(row), resetScroll: false })
  const aside = usePeopleAside({
    email: search.person,
    agent: search.agent,
    unit: search.unit_panel,
    isAdmin,
    onClose: () => go({ ...search, person: undefined, agent: undefined, unit_panel: undefined }),
    onPick: (picked) => go({ ...search, person: picked, agent: undefined, unit_panel: undefined }),
    onPickAgent: (picked) =>
      go({ ...search, person: undefined, agent: picked, unit_panel: undefined }),
    onPickUnit: (picked) =>
      go({ ...search, person: undefined, agent: undefined, unit_panel: picked }),
    onFilterUnit: (picked) => go({ ...search, unit: picked, unit_panel: undefined }),
    onStartChart: (picked) => void navigate({ href: peopleHref({ from: picked }, 'chart') }),
    unitHref: (path) => unitPanelHref(search, 'list', unitParam(path)),
  })
  const go = (next: PeopleSearch) =>
    void navigate({ href: peopleHref(next, 'list'), replace: true, resetScroll: false })
  const setSelection = (next: FacetSelection) =>
    go({
      ...search,
      unit: next.unit?.[0] ?? undefined,
      agents: (next.agents ?? []).length > 0 ? undefined : false,
    })

  return {
    header: {
      title: 'People',
      menu: [{ label: 'Groups', href: GROUPS_PATH }],
      subtitle: directoryEmpty && !isAdmin && !nobody ? ACCOUNTS_ONLY : PEOPLE_SUBTITLE,
      count: nobody ? undefined : 'auto',
    },
    tabs: <PeopleTabs active="list" search={search} />,
    secondaryAction: email ? { label: 'My card', href: personHref(email) } : undefined,
    notice: directoryEmpty && isAdmin && !nobody ? <AccountsOnlyNote /> : undefined,
    aside,
    views: directoryEmpty ? undefined : (
      <ViewTabs
        views={PEOPLE_VIEWS.map((view) => ({
          id: view.id,
          label: view.label,
          href: peopleGroupHref(search, view.id),
          count: viewCount(first?.view_counts, view.id),
          hint: viewHint(view.id),
        }))}
        activeId={search.group ?? 'everyone'}
        description={listHelp(search.group ?? 'everyone')}
        onSelect={(id) => go({ ...search, group: PEOPLE_GROUPS.find((value) => value === id) })}
      />
    ),
    chrome: nobody ? 'none' : undefined,
    search: {
      label: 'Search people',
      placeholder: 'Search by name, title, unit or responsibility',
      value: term,
      onChange: setTerm,
      server: true,
    },
    facets: {
      label: 'Filter people',
      list: facets.list,
      selection: facets.selection,
      onChange: setSelection,
    },
    query: {
      data: rows,
      isPending: source.isPending,
      isError: source.isError,
      error: source.error,
      refetch: () => void source.refetch(),
      total: nobody ? undefined : outside ? (cut ? undefined : rows?.length) : first?.total,
      truncated: outside ? cut : list.hasNextPage,
      more:
        !outside && list.hasNextPage
          ? {
              busy: list.isFetchingNextPage,
              auto: false,
              error: list.isFetchNextPageError,
              onLoad: () => void list.fetchNextPage(),
            }
          : undefined,
    },
    body: {
      columns: peopleColumns({
        row: panelOf,
        person: (picked) => personPanelHref(search, 'list', picked),
      }),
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
    },
  }
}
