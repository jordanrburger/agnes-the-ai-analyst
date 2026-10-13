import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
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
  const { api } = Route.useRouteContext()
  const client = useMemo(() => receivedMemoryApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const view: ReceivedView = search.view === 'dismissed' ? 'dismissed' : 'used'
  const [term, setTerm] = useState(search.q ?? '')
  const [reporting, setReporting] = useState<ReceivedItem | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])

  useEffect(() => {
    setTerm(search.q ?? '')
  }, [search.q])

  useEffect(() => {
    if (term === (search.q ?? '')) return
    const timer = window.setTimeout(() => {
      void navigate({
        resetScroll: false,
        search: (prev) => ({ ...prev, q: term.trim() === '' ? undefined : term.trim() }),
        replace: true,
      })
    }, 250)
    return () => window.clearTimeout(timer)
  }, [term, search.q, navigate])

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
        item.dismissed ? 'Restored. Agnes uses it for you again.' : 'Dismissed for you.',
        'success',
      )
      return queryClient.invalidateQueries({ queryKey: QUERY_KEY })
    },
    onError: (e: Error) => toast('That did not work: ' + e.message, 'error'),
  })

  const report = useMutation({
    mutationFn: ({ item, note }: { item: ReceivedItem; note: string }) =>
      client.report(item.id, note),
    onSuccess: () => {
      setReporting(null)
      toast('Thanks — a reviewer will look at it.', 'success')
    },
    onError: (e: Error) => toast('The report was not sent: ' + e.message, 'error'),
  })

  const counts = {
    used: items.data?.filter((item) => inView(item, 'used')).length,
    dismissed: items.data?.filter((item) => inView(item, 'dismissed')).length,
  }
  const viewHref = (id: ReceivedView) => (id === 'dismissed' ? `${PATH}?view=dismissed` : PATH)
  const selection: FacetSelection = search.domain ? { domain: search.domain } : {}

  return (
    <IndexPage<ReceivedItem>
      header={{ eyebrow: 'Memory', title: 'Items you receive', count: counts.used }}
      intro="These are the facts about your organisation that Agnes uses when it answers you."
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
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}
