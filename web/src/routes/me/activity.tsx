import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { meActivityApi, type ActivitySummary } from '../../features/me-activity/api'
import {
  activityNotes,
  activitySections,
  RECORD_VIEWS,
  RHYTHM_METRICS,
  type RecordView,
  type RhythmMetric,
} from '../../features/me-activity/sections'
import { DetailPage, LoadFailed, StateView, useLookNext } from '../../patterns'
import { termParams } from '../../patterns/listState'
import { brandNames } from '../../brand'
import { useValidatedSearch } from '../../useValidatedSearch'

const VIEW_ALIASES: Record<string, RecordView> = { token: 'tokens', data: 'queries', syncs: 'sync' }

type ActivitySearch = {
  days?: number
  view?: RecordView
  rhythm?: RhythmMetric
  skills_q?: string
  contributors_q?: string
  ratings_q?: string
}

export const Route = createFileRoute('/me/activity')({
  validateSearch: (raw: Record<string, unknown>): ActivitySearch => {
    const days = Number(raw.days)
    const asked = String(raw.view || raw.tab || '')
      .trim()
      .toLowerCase()
    const view = RECORD_VIEWS.find((choice) => choice === (VIEW_ALIASES[asked] ?? asked))
    const rhythm = RHYTHM_METRICS.find((choice) => choice === raw.rhythm)
    return {
      days: days === 7 || days === 30 || days === 90 ? days : undefined,
      view,
      rhythm,
      ...termParams(raw, ['skills_q', 'contributors_q', 'ratings_q']),
    }
  },
  component: MeActivityRoute,
})

function MeActivityRoute() {
  const lookNext = useLookNext()
  const { days = 30, view = 'sessions', rhythm = 'tokens' } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const adminChanges = bootstrap.flags?.guards.chat_admin_writes === true
  const query = useQuery({
    queryKey: ['me-activity', 'summary', days],
    queryFn: () => meActivityApi(api).summary(days),
    placeholderData: keepPreviousData,
  })

  const enterprise = useQuery({
    queryKey: ['me-activity', 'claude-enterprise', days],
    queryFn: () => meActivityApi(api).claudeEnterprise(days),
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
    refetchSummary: query.refetch,
    days,
    updating: query.isPlaceholderData,
    view,
    rhythm,
    onDaysChange: (next: number) => setSearch({ days: next }),
    onRhythmChange: (next: RhythmMetric) => setSearch({ rhythm: next }),
    onViewChange: (next: RecordView) => setSearch({ view: next }),
    enterprise: {
      data: enterprise.data,
      failed: enterprise.isError,
      retry: () => void enterprise.refetch(),
    },
  }

  return (
    <DetailPage<ActivitySummary>
      query={query}
      header={(summary) => ({
        eyebrow: lookNext ? undefined : 'You',
        title: 'Activity center',
        menu: adminChanges
          ? [{ label: 'Admin changes by your chats', href: '/me/admin-changes' }]
          : undefined,
        subtitle: summary.leaderboard
          ? 'Small habits, shared momentum: your progress, your team, and a little friendly competition.'
          : `Small habits add up: how often you show up with ${brandNames(bootstrap.instance).short}, what your sessions reach for, and what they cost.`,
      })}
      notes={activityNotes}
      sections={(summary) => activitySections(summary, context)}
      wide
      loading="Loading your activity…"
      failed={<LoadFailed what="your activity" query={query} />}
      notFound={<StateView state="not_found" message="Activity is not available." />}
    />
  )
}
