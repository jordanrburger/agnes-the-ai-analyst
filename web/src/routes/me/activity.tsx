import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { meActivityApi, type ActivitySummary } from '../../features/me-activity/api'
import { activitySections } from '../../features/me-activity/sections'
import { DetailPage, StateView } from '../../patterns'

type ActivitySearch = { days?: number }

export const Route = createFileRoute('/me/activity')({
  validateSearch: (raw: Record<string, unknown>): ActivitySearch => {
    const days = Number(raw.days)
    return days === 7 || days === 30 || days === 90 ? { days } : {}
  },
  component: MeActivityRoute,
})

function MeActivityRoute() {
  const { days = 30 } = Route.useSearch()
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['me-activity', 'summary', days],
    queryFn: () => meActivityApi(api).summary(days),
  })

  useEffect(() => {
    document.title = `Activity center — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<ActivitySummary>
      query={query}
      header={(summary) => ({
        eyebrow: 'You',
        title: 'Activity center',
        subtitle: `How often you show up, what your sessions reach for — last ${summary.days} days.`,
        menuLabel: 'Time range',
        menu: summary.period_days_choices.map((choice) => ({
          label: choice === summary.days ? `${choice} days (shown)` : `${choice} days`,
          href: `/me/activity?days=${choice}`,
          disabled: choice === summary.days,
        })),
      })}
      sections={activitySections}
      wide
      loading="Loading your activity…"
      failed={<StateView state="failed" message="Failed to load your activity." />}
      notFound={<StateView state="not_found" message="Activity is not available." />}
    />
  )
}
