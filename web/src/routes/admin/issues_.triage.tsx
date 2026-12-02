import { keepPreviousData, useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { createFileRoute, useRouter } from '@tanstack/react-router'
import {
  issueTriageApi,
  type ResponderHistory,
  type TriageHealth,
} from '../../features/admin-issue-triage/api'
import {
  historySections,
  moveKinds,
  historyFilters,
  type HistorySearch,
} from '../../features/admin-issue-triage/history'
import { triageSections } from '../../features/admin-issue-triage/sections'
import { DetailPage, LoadFailed, Note, parseDay, StateView } from '../../patterns'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

function day(raw: unknown): string | undefined {
  return typeof raw === 'string' && parseDay(raw) ? raw : undefined
}

export const Route = createFileRoute('/admin/issues_/triage')({
  validateSearch: (raw: Record<string, unknown>): HistorySearch => ({
    since: day(raw.since),
    until: day(raw.until),
    responder:
      typeof raw.responder === 'number' || (typeof raw.responder === 'string' && raw.responder)
        ? String(raw.responder)
        : undefined,
    move: moveKinds(raw.move),
    q: typeof raw.q === 'string' && raw.q ? raw.q : undefined,
  }),
  component: AdminIssueTriageRoute,
})

function AdminIssueTriageRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const router = useRouter()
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
        eyebrow: `${brandNames(bootstrap.instance).full} Content`,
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
          filters,
          setSearch: (patch) =>
            navigate({
              replace: 'q' in patch,
              resetScroll: false,
              search: (prev) => ({ ...prev, ...patch }),
            }),
          hrefFor: (patch) =>
            router.buildLocation({
              to: '/admin/issues/triage',
              search: { ...search, ...patch },
              hash: 'moves',
            }).href,
        }),
      ]}
      wide
      loading="Loading issue triage…"
      failed={<LoadFailed what="issue triage" query={query} />}
      notFound={<StateView state="not_found" message="Issue triage is not available." />}
    />
  )
}
