import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import {
  FILTER_KEYS,
  GROUP_BYS,
  TELEMETRY_WINDOWS,
  telemetryApi,
  type FilterKey,
  type LlmWindow,
  type TelemetryKpis,
  type TelemetryWindow,
} from '../../features/admin-telemetry/api'
import { telemetrySections, type TelemetrySearch } from '../../features/admin-telemetry/sections'
import { DetailPage, StateView } from '../../patterns'

function oneOf<T extends string>(values: readonly T[], raw: unknown): T | undefined {
  return values.includes(String(raw) as T) ? (String(raw) as T) : undefined
}

function text(raw: unknown): string | undefined {
  return raw == null || String(raw) === '' ? undefined : String(raw)
}

function positive(raw: unknown): number | undefined {
  const value = Number(raw)
  return Number.isInteger(value) && value > 1 ? value : undefined
}

export const Route = createFileRoute('/admin/telemetry')({
  validateSearch: (raw: Record<string, unknown>): TelemetrySearch => ({
    window: oneOf(TELEMETRY_WINDOWS, raw.window),
    group: oneOf(GROUP_BYS, raw.group),
    q: text(raw.q),
    ...(Object.fromEntries(FILTER_KEYS.map((key) => [key, text(raw[key])])) as Partial<
      Record<FilterKey, string>
    >),
    only_errors: String(raw.only_errors) === '1' ? '1' : undefined,
    page: positive(raw.page),
  }),
  component: AdminTelemetryRoute,
})

function hrefFor(search: TelemetrySearch, patch: Partial<TelemetrySearch>): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries({ ...search, ...patch, page: undefined })) {
    if (value !== undefined && value !== '') params.set(key, String(value))
  }
  const query = params.toString()
  return query ? `/admin/telemetry?${query}` : '/admin/telemetry'
}

function AdminTelemetryRoute() {
  const search = Route.useSearch()
  const { window = '10080', q: term = '', page = 1 } = search
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const [llmWindow, setLlmWindow] = useState<LlmWindow>('7d')
  const filters = {
    window,
    q: term.trim(),
    username: search.username,
    tool_name: search.tool_name,
    source: search.source,
    event_type: search.event_type,
    only_errors: search.only_errors === '1',
  }
  const query = useQuery({
    queryKey: ['admin-telemetry', 'kpis', window, ''],
    queryFn: () => telemetryApi(api).kpis({ window, q: '' }),
  })
  const quiet = useQuery({
    queryKey: ['admin-telemetry', 'quiet'],
    queryFn: () => telemetryApi(api).quiet(),
    enabled: bootstrap.quiet_telemetry === true,
    retry: false,
  })

  useEffect(() => {
    document.title = `Telemetry — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const setFilters = (patch: Partial<TelemetrySearch>) =>
    navigate({ resetScroll: false, search: (prev) => ({ ...prev, ...patch, page: undefined }) })

  return (
    <DetailPage<TelemetryKpis>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Telemetry',
        subtitle:
          'Tool and skill invocations from Claude Code and chat. Analysts can query their own via the agnes_telemetry table. For server-side admin and API audit events, see the audit log.',
        menu: [
          { label: 'Audit log', href: '/admin/activity' },
          ...(bootstrap.telemetry_health === true
            ? [{ label: 'Telemetry health', href: '/admin/telemetry/health' }]
            : []),
        ],
      })}
      sections={(kpis) =>
        telemetrySections(kpis, {
          api,
          filters,
          group: search.group,
          page,
          onWindowChange: (value: TelemetryWindow) => setFilters({ window: value }),
          setFilters,
          hrefFor: (patch) => hrefFor(search, patch),
          term,
          setTerm: (value) =>
            navigate({
              replace: true,
              resetScroll: false,
              search: (prev) => ({ ...prev, q: value || undefined, page: undefined }),
            }),
          llmWindow,
          onLlmWindowChange: setLlmWindow,
          quiet: quiet.data,
          appOpens: bootstrap.app_opens_telemetry === true,
        })
      }
      wide
      loading="Loading telemetry…"
      failed={<StateView state="failed" message="Failed to load telemetry." />}
      notFound={<StateView state="not_found" message="Telemetry is not available." />}
    />
  )
}
