import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo } from 'react'
import { AppLink, IndexPage, SectionTabs, ViewTabs } from '../../../../patterns'
import { improvementApi } from '../../../../features/improvement/api'
import { WAITING_STATUSES } from '../../../../features/improvement/format'
import {
  itemColumns,
  itemFacets,
  ITEM_VIEWS,
  itemSearchText,
  type ItemView,
} from '../../../../features/improvement/item-columns'
import {
  IMPROVEMENT_PATH,
  improvementTabs,
  itemPath,
  ITEMS_PATH,
} from '../../../../features/improvement/paths'
import {
  listSearch,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../../features/improvement/listState'
import type { Domain, Item, ProposalSummary } from '../../../../features/improvement/types'

const SUBTITLE =
  'The approved statements agents receive in every conversation, with who each one is shared with, its revisions, evidence, checks and use.'

type ItemsSearch = { view?: ItemView; domain?: string } & ListSearch

function validateSearch(raw: Record<string, unknown>): ItemsSearch {
  return {
    ...listSearch(raw),
    ...(raw.view === 'retired' ? { view: 'retired' as const } : {}),
    ...(typeof raw.domain === 'string' && raw.domain ? { domain: raw.domain } : {}),
  }
}

export const Route = createFileRoute('/admin/improvement/items/')({
  validateSearch,
  component: ItemsRoute,
})

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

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
  names,
  search,
}: {
  count: number
  names: string[]
  search: ListSearch
}) {
  const where = names.length ? ` in ${names.join(', ')}` : ''
  if (count === 0)
    return (
      <>
        No approved item{where} yet, and no proposal{where} is waiting in Review.
      </>
    )
  return (
    <>
      No approved item{where} yet.{' '}
      <AppLink href={viewHref(IMPROVEMENT_PATH, { f: search.f }, undefined)}>
        {plural(count, 'proposal')}
        {where} {count === 1 ? 'is' : 'are'} waiting in Review
      </AppLink>
      .
    </>
  )
}

function ItemsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const search = Route.useSearch()
  const view = search.view ?? 'active'
  const update = useCallback(
    (patch: ListSearch) =>
      void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true }),
    [navigate],
  )
  const { term, setTerm, selection, setSelection } = useListState(search, update)

  const items = useQuery({
    queryKey: ['improvement', 'items', view],
    queryFn: () => client.items({ status: view }),
  })
  const domains = useQuery({ queryKey: ['improvement', 'domains'], queryFn: client.domains })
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
      search: (prev) => ({
        ...prev,
        domain: undefined,
        f: name ? { ...(prev.f ?? {}), domain: [name] } : prev.f,
      }),
      replace: true,
    })
  }, [requestedDomain, domains.data, navigate])

  const domainNames = [...(selection.domain ?? [])]
  const waiting = waitingIn(proposals.data ?? [], domains.data ?? [], domainNames)
  const emptyActive = <WaitingNote count={waiting.length} names={domainNames} search={search} />

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, ITEMS_PATH)} />}
      views={
        <ViewTabs
          views={ITEM_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            href: viewHref(ITEMS_PATH, search, v.id === 'active' ? undefined : v.id),
          }))}
          activeId={view}
          onSelect={(id) =>
            void navigate({
              search: (prev) => ({
                ...prev,
                view: id === 'retired' ? ('retired' as const) : undefined,
              }),
            })
          }
        />
      }
      search={{
        label: 'Search corporate memory',
        placeholder: 'Search corporate memory',
        value: term,
        onChange: setTerm,
        searchText: itemSearchText,
      }}
      facets={{
        label: 'Filter items',
        list: itemFacets(domains.data ?? []),
        selection,
        onChange: setSelection,
        noun: 'item',
      }}
      query={{
        data: items.data,
        isPending: items.isPending,
        isError: items.isError,
        error: items.error,
      }}
      body={{
        columns: itemColumns(domains.data ?? []),
        rowKey: (row) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading corporate memory',
          empty: view === 'active' ? emptyActive : 'No item has been retired.',
          nothingFound: view === 'active' && domainNames.length && !term ? emptyActive : undefined,
          failed: items.error ? 'Failed to load: ' + items.error.message : undefined,
        },
      }}
    />
  )
}
