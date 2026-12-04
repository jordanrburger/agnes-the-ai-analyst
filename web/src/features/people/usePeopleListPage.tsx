import { Button } from '@keboola/design'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useMemo, useRef } from 'react'
import { useBrand } from '../../brand'
import type { IndexPageBase, IndexPageSingle } from '../../patterns'
import { matchesAllTerms } from '../../patterns/quickFilter'
import { peopleApi, peopleKey, searchAll, SEARCH_EVERY_BOUND, unitsKey } from './api'
import {
  accountsOnly,
  AccountsOnlyNote,
  PEOPLE_SUBTITLE,
  emptyMessage,
  emptyAdminAction,
} from './PeopleIndex'
import { DISPLAY_DEFAULTS, displayChanged } from './PeopleDisplay'
import { FIND_LABEL } from './PeopleFind'
import { peopleColumns } from './PeopleTable'
import { PeopleToolbar } from './PeopleToolbar'
import {
  GROUPS_PATH,
  personHref,
  placedUnitPath,
  unitPathOf,
  unitParam,
  type PeopleSearchRow,
  type UnitNode,
} from './model'
import {
  NOT_IN_DIRECTORY_PARAM,
  agentPanelHref,
  peopleHref,
  personPanelHref,
  unitPanelHref,
  type PeopleSearch,
} from './peopleView'
import { PeopleTabs } from './PeopleTabs'
import { effectiveHighlights, includeAgents, listScope } from './peopleScope'
import { whyColumns, rowOfMember } from './peopleWhy'
import { usePeopleAside } from './PersonPanel'
import { useFixingRows } from './useFixingRows'
import type { GroupsLayer } from './useGroupsLayer'
import { useMineUnit } from './useMineUnit'

function narrow(
  rows: readonly PeopleSearchRow[],
  {
    q,
    unit,
    outside,
    units,
  }: {
    q: string | undefined
    unit: string | undefined
    outside: boolean
    units: readonly UnitNode[]
  },
): PeopleSearchRow[] {
  const prefix = unit && !outside ? unitPathOf(unit) : undefined
  return rows
    .filter((row) => (outside ? row.kind === 'person' && !row.in_directory : true))
    .filter((row) => {
      const path = placedUnitPath(row, units) ?? []
      if (prefix && !prefix.every((part, index) => path[index] === part)) return false
      return q
        ? matchesAllTerms(
            [row.name ?? '', row.email ?? '', row.title ?? '', row.unit ?? '', ...path],
            q,
          )
        : true
    })
    .sort((a, b) => (a.name ?? a.email ?? '').localeCompare(b.name ?? b.email ?? ''))
}

export function usePeopleListPage({
  search,
  email,
  isAdmin,
  enabled,
  layer,
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
  enabled: boolean
  layer: GroupsLayer
}): IndexPageBase & IndexPageSingle<PeopleSearchRow> {
  const brand = useBrand()
  const navigate = useNavigate()
  const searchRef = useRef<HTMLInputElement | null>(null)
  const go = (next: PeopleSearch) =>
    void navigate({ href: peopleHref(next, 'list'), replace: true, resetScroll: false })
  const lit = effectiveHighlights(search, isAdmin)
  const mine = useMineUnit(email, enabled && search.who === 'mine')
  const noUnitOfMine = search.who === 'mine' && mine.none === true
  const scope = listScope(search, { isAdmin, mine })
  const outside = search.who === 'unit' && search.unit === NOT_IN_DIRECTORY_PARAM
  const withGroups = scope.clients.includes('groups')
  const withFixing = scope.clients.includes('fixing')
  const onClient = scope.clients.length > 0
  const settled = !scope.waiting && !scope.unavailable
  const fixing = useFixingRows({
    enabled: enabled && withFixing && settled,
    unit: outside ? undefined : scope.unit,
    includeAgents: includeAgents(search),
  })
  const placing = enabled && withGroups && !outside
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units, enabled: placing })
  const unitTree = units.data?.units
  const remote = enabled && !onClient && !scope.waiting
  const views = scope.views
  const query = {
    q: search.q,
    views,
    unit: outside ? undefined : scope.unit,
    includeAgents: includeAgents(search),
  }
  const mixed = enabled && onClient && scope.views.length > 0 && settled
  const union = useQuery({
    queryKey: [...peopleKey(query), 'union', SEARCH_EVERY_BOUND],
    enabled: mixed,
    queryFn: () => searchAll(query, SEARCH_EVERY_BOUND),
  })
  const everyone = useQuery({
    queryKey: [...peopleKey({ q: search.q, views }), 'outside', SEARCH_EVERY_BOUND],
    enabled: remote && outside,
    queryFn: () => searchAll({ q: search.q, views }, SEARCH_EVERY_BOUND),
  })
  const list = useInfiniteQuery({
    queryKey: peopleKey(query),
    enabled: remote && !outside,
    queryFn: ({ pageParam }) => peopleApi.search({ ...query, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? last.next_cursor : undefined),
  })
  const first = list.data?.pages[0]
  const directoryEmpty = first?.directory_empty === true
  const noUnit = scope.unavailable === true || first?.view_unavailable === 'not_in_directory'
  const unavailable = noUnit ? 'not_in_directory' : (first?.view_unavailable ?? null)
  const groupRows = useMemo(() => layer.rows.map(rowOfMember), [layer.rows])
  const clientRows = useMemo<PeopleSearchRow[] | undefined>(() => {
    if (!onClient) return undefined
    if (scope.unavailable) return []
    const merged = new Map<string, PeopleSearchRow>()
    const keep = (rows: readonly PeopleSearchRow[]) =>
      rows.forEach((row) => {
        const key = `${row.kind}:${row.key}`
        if (!merged.has(key)) merged.set(key, row)
      })
    if (mixed)
      keep(narrow(union.data?.items ?? [], { q: undefined, unit: undefined, outside, units: [] }))
    if (withGroups)
      keep(narrow(groupRows, { q: search.q, unit: scope.unit, outside, units: unitTree ?? [] }))
    if (withFixing)
      keep(narrow(fixing.data?.rows ?? [], { q: search.q, unit: undefined, outside, units: [] }))
    return narrow([...merged.values()], {
      q: undefined,
      unit: undefined,
      outside: false,
      units: [],
    })
  }, [
    onClient,
    scope.unavailable,
    scope.unit,
    mixed,
    union.data,
    withGroups,
    groupRows,
    search.q,
    outside,
    unitTree,
    withFixing,
    fixing.data,
  ])
  const clientTruncated =
    !scope.unavailable &&
    ((withGroups && layer.truncated) ||
      (withFixing && fixing.data?.truncated === true) ||
      (mixed && (union.data?.more ?? 0) > 0))
  const failures = [
    withGroups && layer.failed ? layer.error : undefined,
    withFixing && fixing.isError ? fixing.error : undefined,
    mixed && union.isError ? union.error : undefined,
  ].filter((error) => error !== undefined)
  const clientQuery = {
    isError: !scope.unavailable && failures.length > 0,
    error: failures[0] ?? null,
    refetch: () => {
      if (withGroups) layer.retry()
      if (withFixing) void fixing.refetch()
      if (mixed) void union.refetch()
    },
  }
  const rows = useMemo<PeopleSearchRow[] | undefined>(
    () =>
      outside
        ? everyone.data?.items.filter((row) => row.kind === 'person' && !row.in_directory)
        : list.data?.pages.flatMap((page) => page.data),
    [list.data, everyone.data, outside],
  )
  const source = outside ? everyone : list
  const clientPending =
    !scope.unavailable &&
    ((withGroups && (layer.loading || (placing && Boolean(scope.unit) && units.isPending))) ||
      (withFixing && fixing.isPending) ||
      (mixed && union.isPending))
  const cut = outside && (everyone.data?.more ?? 0) > 0
  const narrowed = !noUnit && Boolean(search.q || search.who || lit.length > 0)
  const nobody =
    directoryEmpty &&
    rows?.length === 0 &&
    !search.q &&
    !search.who &&
    lit.length === 0 &&
    !includeAgents(search)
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
    onFilterUnit: (picked) =>
      go({
        ...search,
        who: picked ? 'unit' : undefined,
        unit: picked,
        unit_panel: undefined,
      }),
    onStartChart: (picked) => void navigate({ href: peopleHref({ from: picked }, 'chart') }),
    unitHref: (path) => unitPanelHref(search, 'list', unitParam(path)),
  })
  const shown = clientRows ?? rows
  const reasons = fixing.data?.reasons ?? new Map()

  return {
    header: {
      title: 'People',
      menu: [{ label: 'Groups', href: GROUPS_PATH }],
      subtitle: directoryEmpty && !isAdmin && !nobody ? accountsOnly(brand.full) : PEOPLE_SUBTITLE,
      count: nobody ? undefined : 'auto',
    },
    tabs: nobody ? (
      <PeopleTabs view="list" search={search} isAdmin={isAdmin} noUnitOfMine={noUnitOfMine} />
    ) : (
      <PeopleToolbar
        view="list"
        search={search}
        isAdmin={isAdmin}
        noUnitOfMine={noUnitOfMine}
        layer={layer}
        searchRef={searchRef}
        onFindPerson={(picked) =>
          void navigate({
            href: personPanelHref({ ...search, q: undefined }, 'list', picked),
            resetScroll: false,
          })
        }
        onGroup={(id, label) => layer.add(id, label, { q: undefined })}
      />
    ),
    secondaryAction: email ? { label: 'My card', href: personHref(email) } : undefined,
    notice: directoryEmpty && isAdmin && !nobody ? <AccountsOnlyNote /> : undefined,
    aside,
    chrome: 'none',
    search: {
      label: FIND_LABEL,
      value: search.q ?? '',
      onChange: (q) => go({ ...search, q: q || undefined }),
      onClear: () => go({ ...search, ...DISPLAY_DEFAULTS, q: undefined }),
      server: true,
      drawn: { inputRef: searchRef, filtered: !noUnit && displayChanged(search, isAdmin, 'list') },
    },
    query: {
      data: shown,
      isPending: scope.waiting === true || clientPending || (clientRows ? false : source.isPending),
      isError: clientRows ? clientQuery.isError : source.isError,
      error: clientRows ? clientQuery.error : source.error,
      refetch: () => void (clientRows ? clientQuery.refetch() : source.refetch()),
      narrowed,
      total: nobody
        ? undefined
        : clientRows
          ? clientTruncated
            ? undefined
            : clientRows.length
          : outside
            ? cut
              ? undefined
              : rows?.length
            : first?.total,
      truncated: clientRows ? clientTruncated : outside ? cut : list.hasNextPage,
      more:
        !clientRows && !outside && list.hasNextPage
          ? {
              busy: list.isFetchingNextPage,
              auto: false,
              error: list.isFetchNextPageError,
              onLoad: () => void list.fetchNextPage(),
            }
          : undefined,
    },
    body: {
      columns: peopleColumns(
        {
          row: panelOf,
          person: (picked) => personPanelHref(search, 'list', picked),
        },
        whyColumns(lit, { membership: layer.membership, reasons }),
        clientRows ? 'placement' : 'all',
      ),
      rowKey: (row: PeopleSearchRow) => `${row.kind}:${row.key}`,
      onRowActivate: open,
      sharedCells: true,
      emptyAction: noUnit ? (
        <Button
          variant="secondary"
          onClick={() => go({ ...search, who: undefined, unit: undefined })}
        >
          Show the whole company
        </Button>
      ) : directoryEmpty && isAdmin ? (
        emptyAdminAction()
      ) : undefined,
      messages: {
        loading: 'Loading people…',
        empty: emptyMessage({ directoryEmpty, unavailable }),
        nothingFound: 'Nobody matches.',
        failed: 'People could not be loaded.',
      },
    },
  }
}
