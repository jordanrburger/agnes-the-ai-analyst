import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  ACTIVITY_WINDOWS,
  FILTER_KEYS,
  activityApi,
  type ActivityKpis,
  type FilterKey,
} from '../../features/admin-activity/api'
import { activitySections, type ActivitySearch } from '../../features/admin-activity/sections'
import { DetailPage, LoadFailed, StateView } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

const LIVE_INTERVAL = 30_000

function oneOf<T extends string>(values: readonly T[], raw: unknown): T | undefined {
  return values.includes(String(raw) as T) ? (String(raw) as T) : undefined
}

function text(raw: unknown): string | undefined {
  return raw == null || String(raw) === '' ? undefined : String(raw)
}

function flag(raw: unknown): '1' | undefined {
  return String(raw) === '1' ? '1' : undefined
}

export const Route = createFileRoute('/admin/activity')({
  validateSearch: (raw: Record<string, unknown>): ActivitySearch => ({
    window: oneOf(ACTIVITY_WINDOWS, raw.window),
    q: text(raw.q),
    ...(Object.fromEntries(FILTER_KEYS.map((key) => [key, text(raw[key])])) as Partial<
      Record<FilterKey, string>
    >),
    self_reads: flag(raw.self_reads),
    live: flag(raw.live),
  }),
  component: AdminActivityRoute,
})

function hrefFor(search: ActivitySearch, patch: Partial<ActivitySearch>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries({ ...search, ...patch })) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  const query = params.toString()
  return query ? `/admin/activity?${query}` : '/admin/activity'
}

function AdminActivityRoute() {
  const search = useValidatedSearch(Route)
  const { window = '1440', q: term = '' } = search
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const live = search.live === '1'
  const refetchInterval = live ? LIVE_INTERVAL : false
  const filters = {
    window,
    q: term.trim(),
    self_reads: search.self_reads === '1',
    ...Object.fromEntries(FILTER_KEYS.map((key) => [key, search[key]])),
  }
  const kpis = useQuery({
    queryKey: ['admin-activity', 'kpis', filters],
    queryFn: () => activityApi(api).kpis(filters),
    placeholderData: keepPreviousData,
    refetchInterval,
  })
  const health = useQuery({
    queryKey: ['admin-activity', 'health'],
    queryFn: () => activityApi(api).health(),
    refetchInterval,
  })

  useEffect(() => {
    document.title = `Audit log — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setFilters = (patch: Partial<ActivitySearch>) =>
    navigate({ resetScroll: false, search: (prev) => ({ ...prev, ...patch }) })

  return (
    <DetailPage<ActivityKpis>
      query={kpis}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Audit log',
        subtitle:
          'Server-side admin, API and sync events. For tool and skill invocations from Claude Code and chat, see telemetry.',
        menu: [
          { label: 'Telemetry', href: '/admin/telemetry' },
          { label: 'Sessions', href: '/admin/sessions' },
          ...(bootstrap.flags?.guards.chat_admin_writes === true
            ? [{ label: 'Admin changes by chats', href: '/me/admin-changes' }]
            : []),
        ],
      })}
      sections={(data) =>
        activitySections(data, {
          api,
          filters,
          live,
          health: health.data?.sentence,
          setFilters,
          hrefFor: (patch) => hrefFor(search, patch),
          term,
          setTerm: (value) =>
            navigate({
              replace: true,
              resetScroll: false,
              search: (prev) => ({ ...prev, q: value || undefined }),
            }),
        })
      }
      wide
      loading="Loading the audit log…"
      failed={<LoadFailed what="the audit log" query={kpis} />}
      notFound={<StateView state="not_found" message="The audit log is not available." />}
    />
  )
}
