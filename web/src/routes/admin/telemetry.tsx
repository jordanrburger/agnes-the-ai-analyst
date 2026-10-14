import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import {
  GROUP_BYS,
  TELEMETRY_WINDOWS,
  telemetryApi,
  type GroupBy,
  type LlmWindow,
  type TelemetryKpis,
  type TelemetryWindow,
} from '../../features/admin-telemetry/api'
import { telemetrySections } from '../../features/admin-telemetry/sections'
import { DetailPage, StateView } from '../../patterns'

type TelemetrySearch = { window?: TelemetryWindow; group?: GroupBy; q?: string }

function oneOf<T extends string>(values: readonly T[], raw: unknown): T | undefined {
  return values.includes(String(raw) as T) ? (String(raw) as T) : undefined
}

export const Route = createFileRoute('/admin/telemetry')({
  validateSearch: (raw: Record<string, unknown>): TelemetrySearch => ({
    window: oneOf(TELEMETRY_WINDOWS, raw.window),
    group: oneOf(GROUP_BYS, raw.group),
    q: typeof raw.q === 'string' && raw.q !== '' ? raw.q : undefined,
  }),
  component: AdminTelemetryRoute,
})

function AdminTelemetryRoute() {
  const { window = '10080', q: term = '' } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const [llmWindow, setLlmWindow] = useState<LlmWindow>('7d')
  const filters = { window, q: term.trim() }
  const query = useQuery({
    queryKey: ['admin-telemetry', 'kpis', window, ''],
    queryFn: () => telemetryApi(api).kpis({ window, q: '' }),
  })

  useEffect(() => {
    document.title = `Telemetry — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<TelemetryKpis>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Telemetry',
        subtitle:
          'Tool and skill invocations from Claude Code and chat. Analysts can query their own via the agnes_telemetry table. For server-side admin and API audit events, see the audit log.',
      })}
      sections={(kpis) =>
        telemetrySections(kpis, {
          api,
          filters,
          onWindowChange: (value) =>
            navigate({ resetScroll: false, search: (prev) => ({ ...prev, window: value }) }),
          term,
          setTerm: (value) =>
            navigate({
              replace: true,
              resetScroll: false,
              search: (prev) => ({ ...prev, q: value || undefined }),
            }),
          llmWindow,
          onLlmWindowChange: setLlmWindow,
        })
      }
      wide
      loading="Loading telemetry…"
      failed={<StateView state="failed" message="Failed to load telemetry." />}
      notFound={<StateView state="not_found" message="Telemetry is not available." />}
    />
  )
}
