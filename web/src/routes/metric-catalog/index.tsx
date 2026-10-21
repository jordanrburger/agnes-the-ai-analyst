import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { IndexPage, Note } from '../../patterns'
import { metricsApi } from '../../features/metrics/api'
import { CatalogFilters } from '../../features/metrics/CatalogFilters'
import { metricColumns } from '../../features/metrics/columns'
import type { CatalogSearch, MetricRow } from '../../features/metrics/types'
import { chatSessionId } from '../../features/semantic-model-overview/links'
import { DefinitionsTabs } from '../../features/metrics/DefinitionsTabs'
import { attentionExplanation } from '../../features/metrics/state'
import { metricPath } from '../../features/metrics/url'

const OWNERS = ['mine', 'unassigned'] as const
const APPROVALS = ['attention', 'approved', 'lapsed', 'none'] as const

const chatHref = (session: string) => `/chat?session=${encodeURIComponent(session)}`

function text(raw: unknown): string | undefined {
  return typeof raw === 'string' && raw !== '' ? raw : undefined
}

function textList(raw: unknown): string[] | undefined {
  const values = (Array.isArray(raw) ? raw : [raw])
    .filter((value) => typeof value === 'string' || typeof value === 'number')
    .map(String)
    .filter((value) => value !== '')
  return values.length > 0 ? values : undefined
}

function validateSearch(raw: Record<string, unknown>): CatalogSearch {
  const owner = OWNERS.find((value) => value === raw.owner)
  const approval = APPROVALS.find((value) => value === raw.approval)
  return {
    ...(text(raw.q) && { q: text(raw.q) }),
    ...(textList(raw.domain) && { domain: textList(raw.domain) }),
    ...(textList(raw.source) && { source: textList(raw.source) }),
    ...(textList(raw.model) && { model: textList(raw.model) }),
    ...(raw.no_model === true ||
    raw.no_model === 'true' ||
    raw.no_model === 1 ||
    raw.no_model === '1'
      ? { no_model: true }
      : {}),
    ...(chatSessionId(raw.from_chat) && { from_chat: chatSessionId(raw.from_chat) }),
    ...(owner && { owner }),
    ...(approval && { approval }),
  }
}

export const Route = createFileRoute('/metric-catalog/')({
  validateSearch,
  component: MetricCatalogRoute,
})

function MetricCatalogRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => metricsApi(api), [api])
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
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

  const listSearch = { ...search, from_chat: undefined }
  const list = useQuery({
    queryKey: ['metrics', 'list', listSearch],
    queryFn: () => client.list(listSearch),
  })

  const change = (patch: CatalogSearch) => {
    void navigate({ resetScroll: false, search: (prev) => ({ ...prev, ...patch }) })
  }

  const governance = list.data?.governance !== false
  const detailSearch = search.from_chat ? { from_chat: search.from_chat } : undefined

  return (
    <IndexPage
      tabs={<DefinitionsTabs active="metrics" />}
      header={{
        eyebrow: 'Definitions',
        title: 'Metrics',
        subtitle: 'Every metric you can read, who owns it and whether its calculation is approved.',
        ...(search.from_chat && {
          back: { href: chatHref(search.from_chat), label: 'Conversation' },
        }),
      }}
      search={{
        label: 'Search metrics',
        placeholder: 'Search by name, synonym, id or domain',
        value: term,
        onChange: setTerm,
        server: true,
      }}
      secondaryAction={
        bootstrap.user.is_admin
          ? { label: 'Certification requests', href: '/metric-catalog/requests' }
          : undefined
      }
      notice={
        governance && search.approval === 'attention' ? (
          <Note tone="neutral">{attentionExplanation(bootstrap.user.is_admin)}</Note>
        ) : undefined
      }
      filter={
        <CatalogFilters
          search={search}
          facets={list.data?.facets}
          rows={list.data?.metrics ?? []}
          governance={governance}
          onChange={change}
        />
      }
      query={{
        data: list.data?.metrics,
        isPending: list.isPending,
        isError: list.isError,
        error: list.error,
      }}
      body={{
        columns: metricColumns(
          governance,
          (row: MetricRow) => {
            void navigate({ to: metricPath(row.id), search: detailSearch })
          },
          search.from_chat,
          search.approval === 'attention',
        ),
        rowKey: (row: MetricRow) => row.id,
        onRowActivate: (row: MetricRow) => {
          void navigate({ to: metricPath(row.id), search: detailSearch })
        },
        messages: {
          loading: 'Loading…',
          empty: Object.keys(search).some((key) => key !== 'from_chat') ? (
            <p>No metrics match these filters.</p>
          ) : (
            <p>No metrics are registered yet.</p>
          ),
          failed: list.error ? 'Failed to load: ' + list.error.message : undefined,
        },
      }}
    />
  )
}
