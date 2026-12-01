import { createFileRoute } from '@tanstack/react-router'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { AppLink, IndexPage, LoadMore, Note, ViewTabs } from '../../../../patterns'
import { autopilotOn } from '../../../../features/improvement/autopilot'
import { improvementApi } from '../../../../features/improvement/api'
import { WAITING_STATUSES } from '../../../../features/improvement/format'
import {
  itemColumns,
  itemFacets,
  ITEM_VIEWS,
  type ItemView,
} from '../../../../features/improvement/item-columns'
import {
  fetchItemsPage,
  FIRST_ITEM_PAGE,
  itemFacetCounts,
  itemFilters,
  mergeItemPages,
} from '../../../../features/improvement/itemList'
import {
  IMPROVEMENT_PATH,
  REVIEW_GUIDE_MENU,
  itemPath,
  ITEMS_PATH,
} from '../../../../features/improvement/paths'
import { listSearch, useListState, viewHref, type ListSearch } from '../../../../patterns/listState'
import type {
  Domain,
  Item,
  ItemPage,
  ProposalSummary,
} from '../../../../features/improvement/types'
import { UnclampedSubtitle } from '../../../../features/improvement/UnclampedSubtitle'
import { pluralize } from '../../../../patterns/pluralize'
import { ImprovementTabs } from '../../../../features/improvement/ImprovementTabs'
import { useValidatedSearch } from '../../../../useValidatedSearch'

const PROPOSAL_PAGE = 200

const SUBTITLE =
  'The approved statements agents receive in every conversation, with who each one reaches, its revisions, evidence, checks and use.'

type ItemsSearch = {
  view?: ItemView
  domain?: string
  from?: 'simulate'
  user?: string
} & ListSearch

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

function validateSearch(raw: Record<string, unknown>): ItemsSearch {
  const user = text(raw.user)
  return {
    ...listSearch(raw),
    ...(raw.view === 'retired' ? { view: 'retired' as const } : {}),
    ...(text(raw.domain) ? { domain: text(raw.domain) } : {}),
    ...(raw.from === 'simulate' && user ? { from: 'simulate' as const, user } : {}),
  }
}

function previewPath(userId: string): string {
  return `/admin/users/${encodeURIComponent(userId)}#library`
}

export const Route = createFileRoute('/admin/improvement/items/')({
  validateSearch,
  component: ItemsRoute,
})

function waitingIn(proposals: ProposalSummary[], domains: Domain[], names: string[]) {
  const ids = new Set(domains.filter((d) => names.includes(d.name)).map((d) => d.id))
  return proposals.filter(
    (p) =>
      WAITING_STATUSES.includes(p.status) &&
      (!names.length || p.domain_ids.some((id) => ids.has(id))),
  )
}

function WaitingNote({
  count,
  capped,
  names,
  search,
}: {
  count: number
  capped: boolean
  names: string[]
  search: ListSearch
}) {
  const where = names.length ? ` in ${names.join(', ')}` : ''
  if (count === 0 && !capped)
    return (
      <>
        No approved item{where} yet, and no proposal{where} is waiting in Review.
      </>
    )
  return (
    <>
      No approved item{where} yet.{' '}
      <AppLink href={viewHref(IMPROVEMENT_PATH, { f: search.f }, undefined)}>
        {capped ? 'At least ' : ''}
        {pluralize(count, 'proposal')}
        {where} {count === 1 && !capped ? 'is' : 'are'} waiting in Review
      </AppLink>
      .
    </>
  )
}

function ItemsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const routed = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(routed), [routed])
  const view = search.view ?? 'active'
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, ...patch }),
        replace: true,
      }),
    [navigate],
  )
  const { term, setTerm, selection, setSelection } = useListState(search, update)

  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
  const [shownPage, setShownPage] = useState<ItemPage | undefined>(undefined)
  const filters = itemFilters(view, selection, domains.data ?? [], shownPage, search.q)
  const awaitsDomainNames = (selection.domain?.length ?? 0) > 0 && !domains.data
  const items = useInfiniteQuery({
    queryKey: ['improvement', 'items', filters],
    queryFn: ({ pageParam }) => fetchItemsPage(client, filters, pageParam),
    initialPageParam: FIRST_ITEM_PAGE,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    enabled: !awaitsDomainNames,
  })
  const rows = useMemo(
    () => (items.data ? mergeItemPages(items.data.pages) : undefined),
    [items.data],
  )
  const firstPage = items.data?.pages[0]
  useEffect(() => {
    if (firstPage) setShownPage(firstPage)
  }, [firstPage])
  const failedFirstPage = items.isError && !items.data
  const narrowed = Boolean(search.q) || Object.keys(selection).length > 0
  const proposals = useQuery({
    queryKey: ['improvement', 'proposals', 'memory'],
    queryFn: () => client.proposals({ target_kind: 'memory' }),
  })
  const open = (row: Item) => void navigate({ to: itemPath(row.id) })

  const requestedDomain = search.domain
  useEffect(() => {
    if (!requestedDomain || !domains.data) return
    const name = domains.data.find((d) => d.id === requestedDomain)?.name
    void navigate({
      resetScroll: false,
      search: (prev) => ({
        ...prev,
        domain: undefined,
        f: name ? { ...prev.f, domain: [name] } : prev.f,
      }),
      replace: true,
    })
  }, [requestedDomain, domains.data, navigate])

  const domainNames = [...(selection.domain ?? [])]
  const waiting = waitingIn(proposals.data ?? [], domains.data ?? [], domainNames)
  const capped = (proposals.data?.length ?? 0) >= PROPOSAL_PAGE
  const emptyActive = (
    <WaitingNote count={waiting.length} capped={capped} names={domainNames} search={search} />
  )
  const preview = search.from === 'simulate' && search.user ? search.user : null

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      notice={
        preview ? (
          <Note tone="neutral">
            Opened from a person's Library preview.{' '}
            <AppLink href={previewPath(preview)}>Back to the person</AppLink>
          </Note>
        ) : undefined
      }
      tabs={<ImprovementTabs api={api} bootstrap={bootstrap} path={ITEMS_PATH} />}
      views={
        <ViewTabs
          views={ITEM_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            count: firstPage?.status_counts?.[v.id],
            href: viewHref(ITEMS_PATH, search, v.id === 'active' ? undefined : v.id),
          }))}
          activeId={view}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                view: id === 'retired' ? ('retired' as const) : undefined,
              }),
            })
          }
        />
      }
      search={{
        label: 'Search company memory',
        placeholder: 'Search company memory',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      facets={
        autopilotOn()
          ? undefined
          : {
              label: 'Filter items',
              list: itemFacets(domains.data ?? [], itemFacetCounts(firstPage, domains.data ?? [])),
              selection,
              onChange: setSelection,
              noun: 'item',
            }
      }
      query={{
        data: rows,
        isPending: items.isPending,
        isError: failedFirstPage,
        error: items.error,
        total: firstPage?.total,
        narrowed,
      }}
      body={{
        columns: itemColumns(domains.data ?? []),
        rowKey: (row) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading company memory',
          empty: view === 'active' ? emptyActive : 'No item has been retired.',
          nothingFound: view === 'active' && domainNames.length && !term ? emptyActive : undefined,
          failed:
            failedFirstPage && items.error ? 'Failed to load: ' + items.error.message : undefined,
        },
        footer:
          firstPage && rows ? (
            <LoadMore
              hasMore={items.hasNextPage}
              busy={items.isFetchingNextPage}
              onLoad={() => void items.fetchNextPage()}
              label={items.isFetchNextPageError ? 'Could not load more. Try again' : undefined}
              shown={{ count: rows.length, noun: `of ${pluralize(firstPage.total, 'item')}` }}
            />
          ) : undefined,
      }}
    />
  )
}
