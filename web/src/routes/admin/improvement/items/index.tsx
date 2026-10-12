import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { IndexPage, SectionTabs, ViewTabs } from '../../../../patterns'
import { improvementApi } from '../../../../features/improvement/api'
import {
  itemColumns,
  itemFacets,
  ITEM_VIEWS,
  itemSearchText,
  type ItemView,
} from '../../../../features/improvement/item-columns'
import { improvementTabs, itemPath, ITEMS_PATH } from '../../../../features/improvement/paths'
import {
  listSearch,
  useListState,
  viewHref,
  type ListSearch,
} from '../../../../features/improvement/listState'
import type { Item } from '../../../../features/improvement/types'

const SUBTITLE =
  'What memory holds today, each item with its revisions, the evidence behind it, its checks and the conversations that used it.'

function validateSearch(raw: Record<string, unknown>): { view?: ItemView } & ListSearch {
  return { ...listSearch(raw), ...viewSearch(raw) }
}

function viewSearch(raw: Record<string, unknown>): { view?: ItemView } {
  return raw.view === 'retired' ? { view: 'retired' } : {}
}

export const Route = createFileRoute('/admin/improvement/items/')({
  validateSearch,
  component: ItemsRoute,
})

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
  const open = (row: Item) => void navigate({ to: itemPath(row.id) })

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
        label: 'Search memory items',
        placeholder: 'Search memory items',
        value: term,
        onChange: setTerm,
        searchText: itemSearchText,
      }}
      facets={{
        label: 'Filter memory items',
        list: itemFacets(domains.data ?? []),
        selection,
        onChange: setSelection,
        noun: 'memory item',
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
          loading: 'Loading memory items',
          empty: view === 'active' ? 'Memory holds no items yet.' : 'No item has been retired.',
          failed: items.error ? 'Failed to load: ' + items.error.message : undefined,
        },
      }}
    />
  )
}
