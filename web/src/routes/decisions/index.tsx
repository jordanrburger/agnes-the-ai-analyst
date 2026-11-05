import { createFileRoute } from '@tanstack/react-router'
import { useInfiniteQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { IndexPage, ViewTabs } from '../../patterns'
import { LoadMore } from '../../features/certified-queries/LoadMore'
import { DECISIONS_PAGE_SIZE, decisionsApi } from '../../features/decisions/api'
import { decisionColumns } from '../../features/decisions/columns'
import { REQUESTS_PATH } from '../../features/decisions/requests'
import { STATUS_VIEWS } from '../../features/decisions/status'
import {
  DECISIONS_PATH,
  decisionPath,
  holdsDecisionRights,
  type Decision,
  type DecisionSearch,
} from '../../features/decisions/types'

const STATUSES = ['pending', 'all'] as const

function validateSearch(raw: Record<string, unknown>): DecisionSearch {
  const status = STATUSES.find((value) => value === raw.status)
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  return { ...(q && { q }), ...(status && { status }) }
}

export const Route = createFileRoute('/decisions/')({
  validateSearch,
  component: DecisionsRoute,
})

function viewHref(search: DecisionSearch, status: string): string {
  const params = new URLSearchParams()
  if (search.q) params.set('q', search.q)
  if (status !== 'active') params.set('status', status)
  const query = params.toString()
  return query ? `${DECISIONS_PATH}?${query}` : DECISIONS_PATH
}

function emptyMessage(search: DecisionSearch, status: string): string {
  if (search.q) return 'No decision matches the filter.'
  if (status === 'pending') return 'No decision is waiting for confirmation.'
  if (status === 'active') return 'No binding decisions yet.'
  return 'No decisions have been recorded yet.'
}

function DecisionsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => decisionsApi(api), [api])
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const navigate = Route.useNavigate()
  const status = search.status ?? 'active'
  const [term, setTerm] = useState(search.q ?? '')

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

  const list = useInfiniteQuery({
    queryKey: ['decisions', 'list', status, search.q ?? ''],
    queryFn: ({ pageParam }) => client.list({ status, q: search.q, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) =>
      last.has_more ? pages.length * DECISIONS_PAGE_SIZE : undefined,
  })

  const rows = useMemo(() => list.data?.pages.flatMap((page) => page.items), [list.data])
  const canRecord = holdsDecisionRights(list.data?.pages[0]?.decision_domain_ids)

  const open = (row: Decision) => {
    void navigate({ to: decisionPath(row.id) })
  }

  return (
    <IndexPage
      header={{
        eyebrow: 'Knowledge',
        title: 'Decisions',
        subtitle: 'What the organization has decided. Every agent follows the binding ones.',
      }}
      primaryAction={
        canRecord ? { label: 'Record a decision', href: `${DECISIONS_PATH}/new` } : undefined
      }
      secondaryAction={{ label: 'Decision requests', href: REQUESTS_PATH }}
      search={{
        label: 'Filter decisions',
        placeholder: 'Filter decisions…',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      views={
        <ViewTabs
          views={STATUS_VIEWS.map((view) => ({
            id: view.id,
            label: view.label,
            href: viewHref(search, view.id),
          }))}
          activeId={status}
          onSelect={(id) => {
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                status: id === 'active' ? undefined : (id as DecisionSearch['status']),
              }),
            })
          }}
        />
      }
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: decisionColumns(open),
        rowKey: (row: Decision) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading decisions',
          empty: <p>{emptyMessage(search, status)}</p>,
          failed: list.error ? 'Failed to load: ' + list.error.message : undefined,
        },
        footer: list.hasNextPage ? (
          <LoadMore loading={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()} />
        ) : undefined,
      }}
    />
  )
}
