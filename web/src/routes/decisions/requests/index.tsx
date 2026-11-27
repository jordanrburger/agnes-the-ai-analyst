import { createFileRoute } from '@tanstack/react-router'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { IndexPage, ViewTabs } from '../../../patterns'
import { LoadMore } from '../../../features/certified-queries/LoadMore'
import { decisionsApi } from '../../../features/decisions/api'
import { requestColumns } from '../../../features/decisions/request-columns'
import {
  decisionRequestsApi,
  newRequestPath,
  REQUESTS_PAGE_SIZE,
  REQUESTS_PATH,
  requestPath,
  type DecisionRequest,
  type RequestScope,
  type RequestStatusFilter,
} from '../../../features/decisions/requests'
import { DECISIONS_PATH } from '../../../features/decisions/types'
import { useKnowledgeBack } from '../../../features/knowledge/tabs'

type RequestView = 'routed' | 'mine' | 'drafts' | 'all'

interface RequestSearch {
  view?: RequestView
  q?: string
}

const VIEWS: Record<
  RequestView,
  { label: string; scope: RequestScope; status: RequestStatusFilter }
> = {
  routed: { label: 'To decide', scope: 'routed', status: 'open' },
  mine: { label: 'Asked by me', scope: 'mine', status: 'all' },
  drafts: { label: 'Drafts', scope: 'mine', status: 'draft' },
  all: { label: 'All', scope: 'all', status: 'all' },
}

function validateSearch(raw: Record<string, unknown>): RequestSearch {
  const view = (Object.keys(VIEWS) as RequestView[]).find((id) => id === raw.view)
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  return { ...(view && { view }), ...(q && { q }) }
}

export const Route = createFileRoute('/decisions/requests/')({
  validateSearch,
  component: DecisionRequestsRoute,
})

function emptyMessage(view: RequestView, q: string | undefined): string {
  if (q) return 'No request matches the filter.'
  if (view === 'routed') return 'Nothing is waiting for a decision in your domains.'
  if (view === 'drafts') return 'No drafts. Requests your agents draft for you wait here.'
  if (view === 'mine') return 'You have not asked for a decision yet.'
  return 'Nobody has asked for a decision yet.'
}

function DecisionRequestsRoute() {
  const decisionsBack = useKnowledgeBack('decisions', DECISIONS_PATH)
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => decisionRequestsApi(api), [api])
  const decisions = useMemo(() => decisionsApi(api), [api])
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const [term, setTerm] = useState(search.q ?? '')

  const rights = useQuery({
    queryKey: ['decisions', 'domains'],
    queryFn: () => decisions.decisionDomains(),
  })
  const decides = rights.data === null || (rights.data?.length ?? 0) > 0
  const isAdmin = bootstrap.user.is_admin
  const available = (Object.keys(VIEWS) as RequestView[]).filter(
    (id) => (id !== 'routed' || decides) && (id !== 'all' || isAdmin),
  )
  const fallback: RequestView = decides ? 'routed' : 'mine'
  const view: RequestView = search.view && available.includes(search.view) ? search.view : fallback
  const { scope, status } = VIEWS[view]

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
    queryKey: ['decision-requests', 'list', scope, status, search.q ?? ''],
    queryFn: ({ pageParam }) => client.list({ scope, status, q: search.q, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (last, pages) =>
      last.has_more ? pages.length * REQUESTS_PAGE_SIZE : undefined,
    enabled: !rights.isPending,
  })
  const rows = useMemo(() => list.data?.pages.flatMap((page) => page.items), [list.data])

  const open = (row: DecisionRequest) => {
    void navigate({ to: requestPath(row.id) })
  }
  const href = (id: RequestView) => {
    const params = new URLSearchParams({ view: id })
    if (search.q) params.set('q', search.q)
    return `${REQUESTS_PATH}?${params.toString()}`
  }

  return (
    <IndexPage
      header={{
        eyebrow: 'Decisions',
        title: 'Decision requests',
        subtitle:
          'Questions the organization has not decided yet. Each one goes to the people who decide for its domain.',
        back: decisionsBack,
      }}
      primaryAction={{ label: 'Ask for a decision', href: newRequestPath() }}
      search={{
        label: 'Filter requests',
        placeholder: 'Filter requests…',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      views={
        <ViewTabs
          views={available.map((id) => ({ id, label: VIEWS[id].label, href: href(id) }))}
          activeId={view}
          onSelect={(id) => {
            void navigate({
              resetScroll: false,
              search: (prev) => ({ ...prev, view: id as RequestView }),
            })
          }}
        />
      }
      query={{
        data: rows,
        isPending: rights.isPending || list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: requestColumns(open),
        rowKey: (row: DecisionRequest) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading decision requests',
          empty: <p>{emptyMessage(view, search.q)}</p>,
          failed: list.error ? 'Failed to load: ' + list.error.message : undefined,
        },
        footer: list.hasNextPage ? (
          <LoadMore loading={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()} />
        ) : undefined,
      }}
    />
  )
}
