import { createFileRoute } from '@tanstack/react-router'
import { pageOpens } from '../../routeGate'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { toast } from '../../patterns/toast'
import { IndexPage, ViewTabs, type FacetSelection } from '../../patterns'
import { receivedMemoryApi, type ReceivedItem } from '../../features/received-memory/api'
import {
  inView,
  itemSearchText,
  RECEIVED_COLUMNS,
  RECEIVED_VIEWS,
  receivedRowActions,
  type ReceivedView,
} from '../../features/received-memory/columns'
import { ReportDialog } from '../../features/received-memory/ReportDialog'
import { humanError } from '../../api/errorMessages'
import { useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'
import { useBrand } from '../../brand'

const PATH = '/memory/items'
const QUERY_KEY = ['memory', 'received'] as const

type ItemsSearch = { view?: 'dismissed'; q?: string; domain?: string[] }

function validateSearch(raw: Record<string, unknown>): ItemsSearch {
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  const domain = Array.isArray(raw.domain)
    ? raw.domain.filter((value): value is string => typeof value === 'string')
    : typeof raw.domain === 'string'
      ? [raw.domain]
      : []
  return {
    ...(raw.view === 'dismissed' && { view: 'dismissed' as const }),
    ...(q && { q }),
    ...(domain.length > 0 && { domain }),
  }
}

export const Route = createFileRoute('/memory/items')({
  validateSearch,
  component: ReceivedItemsRoute,
})

function ReceivedItemsRoute() {
  const brand = useBrand()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => receivedMemoryApi(api), [api])
  const queryClient = useQueryClient()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const view: ReceivedView = search.view === 'dismissed' ? 'dismissed' : 'used'
  const { term, setTerm } = useUrlSearchTerm()
  const [reporting, setReporting] = useState<ReceivedItem | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])

  const items = useQuery({ queryKey: QUERY_KEY, queryFn: () => client.list() })
  const rows = useMemo(() => items.data?.filter((item) => inView(item, view)), [items.data, view])

  const toggle = useMutation({
    onMutate: (item: ReceivedItem) => setWriting((current) => [...current, item.id]),
    onSettled: (_result, _error, item: ReceivedItem) =>
      setWriting((current) => current.filter((id) => id !== item.id)),
    mutationFn: (item: ReceivedItem) =>
      item.dismissed ? client.restore(item.id) : client.dismiss(item.id),
    onSuccess: (_result, item: ReceivedItem) => {
      toast(
        item.dismissed ? `Restored. ${brand.full} uses it for you again.` : 'Dismissed for you.',
        'success',
      )
      return queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    },
    onError: (e: Error) => toast('That did not work: ' + humanError(e), 'error'),
  })

  const report = useMutation({
    mutationFn: ({ item, note }: { item: ReceivedItem; note: string }) =>
      client.report(item.id, note),
    onSuccess: () => {
      setReporting(null)
      toast('Thanks — a reviewer will look at it.', 'success')
    },
    onError: (e: Error) => toast('The report was not sent: ' + humanError(e), 'error'),
  })

  const counts = {
    used: items.data?.filter((item) => inView(item, 'used')).length,
    dismissed: items.data?.filter((item) => inView(item, 'dismissed')).length,
  }
  const viewHref = (id: ReceivedView) => (id === 'dismissed' ? `${PATH}?view=dismissed` : PATH)
  const selection: FacetSelection = search.domain ? { domain: search.domain } : {}

  return (
    <IndexPage<ReceivedItem>
      header={{
        title: 'Company memory I get',
        count: counts.used,
        back: pageOpens(bootstrap, '/settings/memory')
          ? { href: '/settings/memory', label: 'My memory' }
          : undefined,
      }}
      intro={`These are the facts about your organisation that ${brand.full} uses when it answers you.`}
      views={
        <ViewTabs
          views={RECEIVED_VIEWS.map((v) => ({
            id: v.id,
            label: v.label,
            href: viewHref(v.id),
            count: counts[v.id],
          }))}
          activeId={view}
          onSelect={(id) => {
            void navigate({
              resetScroll: false,
              search: (prev) => ({ ...prev, view: id === 'dismissed' ? 'dismissed' : undefined }),
            })
          }}
        />
      }
      search={{
        label: 'Search memory items',
        placeholder: 'Search by title or text',
        value: term,
        onChange: setTerm,
        searchText: itemSearchText,
      }}
      facets={{
        label: 'Filter memory items',
        list: [
          { key: 'domain', label: 'Domain', values: (item: ReceivedItem) => item.domain_names },
        ],
        selection,
        onChange: (next: FacetSelection) => {
          const domain = next.domain ?? []
          void navigate({
            resetScroll: false,
            search: (prev) => ({ ...prev, domain: domain.length > 0 ? [...domain] : undefined }),
          })
        },
        noun: 'memory item',
      }}
      query={{
        data: rows,
        isPending: items.isPending,
        isError: items.isError,
        error: items.error,
      }}
      body={{
        columns: RECEIVED_COLUMNS,
        rowKey: (item) => item.id,
        rowActions: (item) =>
          receivedRowActions(
            item,
            {
              onDismiss: (row) => toggle.mutate(row),
              onRestore: (row) => toggle.mutate(row),
              onReport: setReporting,
            },
            writing.includes(item.id),
          ),
        messages: {
          loading: 'Loading the memory items you receive…',
          empty:
            view === 'dismissed'
              ? 'You have not dismissed any memory items.'
              : 'No memory items reach you yet.',
          nothingFound: 'No memory item matches.',
          failed: items.error ? 'Failed to load: ' + items.error.message : undefined,
        },
      }}
    >
      <ReportDialog
        item={reporting}
        busy={report.isPending}
        onSubmit={(item, note) => report.mutate({ item, note })}
        onDismiss={() => setReporting(null)}
      />
    </IndexPage>
  )
}
