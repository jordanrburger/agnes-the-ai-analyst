import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useRef } from 'react'
import {
  meActivityApi,
  PERIOD_CHOICES,
  queriesPagesQuery,
  SESSIONS_PAGE,
  sessionsQuery,
  summaryQuery,
  syncPagesQuery,
  tokensQuery,
} from '../../features/me-activity/api'
import {
  activityNotes,
  activitySections,
  DEFAULT_RHYTHM,
  RECORD_VIEWS,
  RHYTHM_METRICS,
  type RecordView,
  type RhythmMetric,
} from '../../features/me-activity/sections'
import { DetailPage, LoadFailed, StateView, useLookNext } from '../../patterns'
import { termParams } from '../../patterns/listState'
import { brandNames } from '../../brand'
import { useScrollToHash } from '../../patterns/scrollToHash'
import { useValidatedSearch } from '../../useValidatedSearch'

const VIEW_ALIASES: Record<string, RecordView> = { token: 'tokens', data: 'queries', syncs: 'sync' }

type ActivitySearch = {
  days?: number
  view?: RecordView
  rhythm?: RhythmMetric
  skills_q?: string
  contributors_q?: string
  offset?: number
}

export const Route = createFileRoute('/me/activity')({
  validateSearch: (raw: Record<string, unknown>): ActivitySearch => {
    const days = Number(raw.days)
    const asked = String(raw.view || raw.tab || '')
      .trim()
      .toLowerCase()
    const view = RECORD_VIEWS.find((choice) => choice === (VIEW_ALIASES[asked] ?? asked))
    const rhythm = RHYTHM_METRICS.find((choice) => choice === raw.rhythm)
    const offset = Number(raw.offset)
    const aligned = Number.isInteger(offset) ? offset - (offset % SESSIONS_PAGE) : 0
    return {
      days: PERIOD_CHOICES.find((choice) => choice === days),
      view,
      rhythm,
      ...termParams(raw, ['skills_q', 'contributors_q']),
      offset: aligned > 0 ? aligned : undefined,
    }
  },
  component: MeActivityRoute,
})

function MeActivityRoute() {
  const lookNext = useLookNext()
  const {
    days = PERIOD_CHOICES[1],
    view = 'sessions',
    rhythm = DEFAULT_RHYTHM,
    offset = 0,
  } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const adminChanges = bootstrap.flags?.guards.chat_admin_writes === true
  const queryClient = useQueryClient()
  const summary = useQuery(summaryQuery(api, days))
  const tokens = useQuery(tokensQuery(api, days))
  const sessions = useQuery(sessionsQuery(api, days, 0))
  const settled = [summary, tokens, sessions].every((q) => q.isSuccess && !q.isPlaceholderData)
  const prefetchedDays = useRef<number | null>(null)

  useEffect(() => {
    if (!settled || prefetchedDays.current === days) return
    prefetchedDays.current = days
    for (const other of PERIOD_CHOICES) {
      if (other === days) continue
      void queryClient.prefetchQuery(tokensQuery(api, other))
      void queryClient.prefetchQuery(sessionsQuery(api, other, 0))
    }
    void queryClient.prefetchInfiniteQuery(queriesPagesQuery(api, days))
    void queryClient.prefetchInfiniteQuery(syncPagesQuery(api, days))
  }, [settled, days, api, queryClient])

  useScrollToHash(summary.data !== undefined)

  const enterprise = useQuery({
    queryKey: ['me-activity', 'claude-enterprise', days],
    queryFn: ({ signal }) => meActivityApi(api).claudeEnterprise(days, signal),
    staleTime: 5 * 60_000,
    placeholderData: keepPreviousData,
  })

  useEffect(() => {
    document.title = `Activity center — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setSearch = (patch: ActivitySearch) =>
    void navigate({ search: (prev) => ({ ...prev, ...patch }), replace: true, resetScroll: false })
  const context = {
    api,
    days,
    offset,
    updating: summary.isPlaceholderData,
    summary,
    view,
    rhythm,
    onDaysChange: (next: number) => setSearch({ days: next, offset: undefined }),
    onRhythmChange: (next: RhythmMetric) => setSearch({ rhythm: next }),
    onViewChange: (next: RecordView) => setSearch({ view: next, offset: undefined }),
    onOffsetChange: (next: number) => setSearch({ offset: next > 0 ? next : undefined }),
    enterprise: {
      data: enterprise.data,
      failed: enterprise.isError,
      retry: () => void enterprise.refetch(),
    },
  }

  return (
    <DetailPage<typeof context>
      query={{ data: context, isPending: false, isError: false }}
      header={({ summary: { data } }) => ({
        eyebrow: lookNext ? undefined : 'You',
        title: 'Activity center',
        menu: adminChanges
          ? [{ label: 'Admin changes by your chats', href: '/me/admin-changes' }]
          : undefined,
        subtitle: data?.leaderboard
          ? 'Small habits, shared momentum: your progress, your team, and a little friendly competition.'
          : `Small habits add up: how often you show up with ${brandNames(bootstrap.instance).short}, what your sessions reach for, and what they cost.`,
      })}
      notes={({ summary: { data } }) => activityNotes(data)}
      sections={activitySections}
      wide
      loading="Loading your activity…"
      failed={<LoadFailed what="your activity" query={summary} />}
      notFound={<StateView state="not_found" message="Activity is not available." />}
    />
  )
}
