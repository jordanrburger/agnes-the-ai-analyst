import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import {
  TELEMETRY_WINDOWS,
  telemetryApi,
  type LlmWindow,
  type TelemetryKpis,
  type TelemetryWindow,
} from '../../features/admin-telemetry/api'
import { telemetrySections } from '../../features/admin-telemetry/sections'
import { DetailPage, StateView } from '../../patterns'

type TelemetrySearch = { window?: TelemetryWindow }

export const Route = createFileRoute('/admin/telemetry')({
  validateSearch: (raw: Record<string, unknown>): TelemetrySearch =>
    TELEMETRY_WINDOWS.includes(String(raw.window) as TelemetryWindow)
      ? { window: String(raw.window) as TelemetryWindow }
      : {},
  component: AdminTelemetryRoute,
})

function AdminTelemetryRoute() {
  const { window = '10080' } = Route.useSearch()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const [term, setTerm] = useState('')
  const [llmWindow, setLlmWindow] = useState<LlmWindow>('7d')
  const filters = { window, q: term.trim() }
  const query = useQuery({
    queryKey: ['admin-telemetry', 'kpis', filters.window, filters.q],
    queryFn: () => telemetryApi(api).kpis(filters),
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
          setTerm,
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
