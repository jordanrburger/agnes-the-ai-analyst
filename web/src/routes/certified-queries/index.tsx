import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useInfiniteQuery } from '@tanstack/react-query'
import { IndexPage, ViewTabs, type FacetSelection } from '../../patterns'
import { certifiedQueriesApi } from '../../features/certified-queries/api'
import { LoadMore } from '../../features/certified-queries/LoadMore'
import { queryColumns } from '../../features/certified-queries/columns'
import { OWNER_FACET_VALUE, STATE_VIEWS } from '../../features/certified-queries/state'
import type { CertifiedQuery, QuerySearch } from '../../features/certified-queries/types'
import { CERTIFIED_QUERIES_PATH, certifiedQueryPath } from '../../features/certified-queries/url'
import { DefinitionsTabs } from '../../features/metrics/DefinitionsTabs'

const OWNERS = ['mine'] as const
const STATES = ['certified', 'stale', 'uncertified'] as const

function validateSearch(raw: Record<string, unknown>): QuerySearch {
  const owner = OWNERS.find((value) => value === raw.owner)
  const state = STATES.find((value) => value === raw.state)
  const q = typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined
  return { ...(q && { q }), ...(owner && { owner }), ...(state && { state }) }
}

export const Route = createFileRoute('/certified-queries/')({
  validateSearch,
  component: CertifiedQueriesRoute,
})

function viewHref(search: QuerySearch, state: string): string {
  const params = new URLSearchParams()
  if (search.q) params.set('q', search.q)
  if (search.owner) params.set('owner', search.owner)
  if (state !== 'all') params.set('state', state)
  const query = params.toString()
  return query ? `${CERTIFIED_QUERIES_PATH}?${query}` : CERTIFIED_QUERIES_PATH
}

function CertifiedQueriesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => certifiedQueriesApi(api), [api])
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const navigate = Route.useNavigate()
  const ownerSelection: FacetSelection = search.owner ? { owner: [OWNER_FACET_VALUE] } : {}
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
    queryKey: ['certified-queries', 'list', search],
    queryFn: ({ pageParam }) => client.page(search, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
  })

  const rows = useMemo(() => list.data?.pages.flatMap((page) => page.data), [list.data])

  const open = (row: CertifiedQuery) => {
    void navigate({ to: certifiedQueryPath(row.slug) })
  }

  return (
    <IndexPage
      tabs={<DefinitionsTabs active="certified" />}
      header={{
        eyebrow: 'Definitions',
        title: 'Certified queries',
        subtitle:
          'Questions with a vetted SQL answer, who owns each one and whether its result is certified.',
      }}
      search={{
        label: 'Search certified queries',
        placeholder: 'Search by title, slug, question or metric',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      views={
        <ViewTabs
          views={STATE_VIEWS.map((view) => ({
            id: view.id,
            label: view.label,
            href: viewHref(search, view.id),
          }))}
          activeId={search.state ?? 'all'}
          onSelect={(id) => {
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                state: id === 'all' ? undefined : (id as QuerySearch['state']),
              }),
            })
          }}
        />
      }
      facets={{
        label: 'Filter certified queries',
        list: [
          {
            key: 'owner',
            label: 'Owner',
            values: (row: CertifiedQuery) =>
              row.owner?.user_id === bootstrap.user.id ? [OWNER_FACET_VALUE] : [],
            options: [OWNER_FACET_VALUE],
          },
        ],
        selection: ownerSelection,
        onChange: (next: FacetSelection) => {
          void navigate({
            resetScroll: false,
            search: (prev) => ({
              ...prev,
              owner: (next.owner ?? []).length > 0 ? 'mine' : undefined,
            }),
          })
        },
        noun: list.hasNextPage ? undefined : 'certified query',
      }}
      query={{
        data: rows,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: queryColumns(open),
        rowKey: (row: CertifiedQuery) => row.id,
        onRowActivate: open,
        messages: {
          loading: 'Loading…',
          empty:
            Object.keys(search).length > 0
              ? 'No certified queries match these filters.'
              : 'No certified queries have been created yet.',
          failed: list.error ? 'Failed to load: ' + list.error.message : undefined,
        },
        footer: list.hasNextPage ? (
          <LoadMore loading={list.isFetchingNextPage} onClick={() => void list.fetchNextPage()} />
        ) : undefined,
      }}
    />
  )
}
