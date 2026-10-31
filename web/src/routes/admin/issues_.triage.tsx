import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import {
  issueTriageApi,
  type ResponderHistory,
  type TriageHealth,
} from '../../features/admin-issue-triage/api'
import {
  MOVE_KINDS,
  historyFilters,
  historySections,
  type HistorySearch,
} from '../../features/admin-issue-triage/history'
import { triageSections } from '../../features/admin-issue-triage/sections'
import { DetailPage, Note, StateView } from '../../patterns'

const DAY = /^\d{4}-\d{2}-\d{2}$/

function day(raw: unknown): string | undefined {
  return typeof raw === 'string' && DAY.test(raw) ? raw : undefined
}

function moves(raw: unknown): string[] | undefined {
  const list = (Array.isArray(raw) ? raw : [raw]).filter((value): value is string =>
    (MOVE_KINDS as readonly unknown[]).includes(value),
  )
  return list.length > 0 ? list : undefined
}

export const Route = createFileRoute('/admin/issues_/triage')({
  validateSearch: (raw: Record<string, unknown>): HistorySearch => ({
    since: day(raw.since),
    until: day(raw.until),
    responder:
      typeof raw.responder === 'number' || (typeof raw.responder === 'string' && raw.responder)
        ? String(raw.responder)
        : undefined,
    move: moves(raw.move),
    q: typeof raw.q === 'string' && raw.q ? raw.q : undefined,
  }),
  component: AdminIssueTriageRoute,
})

function hrefFor(search: HistorySearch, patch: Partial<HistorySearch>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries({ ...search, ...patch })) {
    if (value === undefined || value === '') continue
    params.set(key, Array.isArray(value) ? JSON.stringify(value) : String(value))
  }
  const query = params.toString()
  return query ? `/admin/issues/triage?${query}#moves` : '/admin/issues/triage#moves'
}

function AdminIssueTriageRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const query = useQuery({
    queryKey: ['admin-issue-triage-health'],
    queryFn: () => issueTriageApi(api).health(),
    refetchInterval: 60_000,
  })
  const filters = historyFilters(search)
  const history = useInfiniteQuery({
    queryKey: ['admin-issue-triage-history', filters],
    queryFn: ({ pageParam }): Promise<ResponderHistory> =>
      issueTriageApi(api).history(filters, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
    placeholderData: keepPreviousData,
  })

  return (
    <DetailPage<TriageHealth>
      query={query}
      header={() => ({
        eyebrow: `${bootstrap.instance.brand || 'Agnes'} Content`,
        title: 'Issue triage',
        subtitle:
          'Who holds the open reports and for how long, how often triage was unsure or failed, what still waits for it, and which reports went to whom over a period.',
        back: { href: '/admin/issues', label: 'Issue reports' },
      })}
      notes={(health) =>
        health.enabled ? null : (
          <Note tone="neutral">
            The triage rubric is off, so new reports go to the support tracker without triage. Turn
            it on with <code>agnes admin issue rubric set</code>.
          </Note>
        )
      }
      sections={(health) => [
        ...triageSections(health),
        ...historySections({
          query: history,
          search,
          setSearch: (patch) =>
            navigate({
              replace: 'q' in patch,
              resetScroll: false,
              search: (prev) => ({ ...prev, ...patch }),
            }),
          hrefFor: (patch) => hrefFor(search, patch),
        }),
      ]}
      wide
      loading="Loading issue triage…"
      failed={<StateView state="failed" message="Failed to load issue triage." />}
      notFound={<StateView state="not_found" message="Issue triage is not available." />}
    />
  )
}
