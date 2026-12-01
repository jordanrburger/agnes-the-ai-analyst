import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import {
  DEFAULT_HEALTH_WINDOW,
  HEALTH_WINDOWS,
  telemetryHealthApi,
  type HealthWindow,
  type TelemetryHealth,
} from '../../features/admin-telemetry-health/api'
import { healthSections } from '../../features/admin-telemetry-health/sections'
import { DetailPage, LoadFailed, Note, StateView } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

type HealthSearch = { window?: HealthWindow }

export const Route = createFileRoute('/admin/telemetry_/health')({
  validateSearch: (raw: Record<string, unknown>): HealthSearch => {
    const window = HEALTH_WINDOWS.find((choice) => choice === raw.window)
    return { window: window && window !== DEFAULT_HEALTH_WINDOW ? window : undefined }
  },
  component: AdminTelemetryHealthRoute,
})

function AdminTelemetryHealthRoute() {
  const { window = DEFAULT_HEALTH_WINDOW } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const query = useQuery({
    queryKey: ['admin-telemetry-health', window],
    queryFn: () => telemetryHealthApi(api).report(window),
    placeholderData: keepPreviousData,
    refetchInterval: 60_000,
  })

  useEffect(() => {
    document.title = `Telemetry health — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  return (
    <DetailPage<TelemetryHealth>
      query={query}
      header={() => ({
        eyebrow: 'Activity center',
        title: 'Telemetry health',
        subtitle:
          'Whether session telemetry is being refused, whether the server keeps up, and who is covered.',
        back: { href: '/admin/telemetry', label: 'Telemetry' },
      })}
      notes={(report) =>
        report.ledger.covers_period ? null : (
          <Note tone="neutral">
            Counting started{' '}
            {report.ledger.counting_since ? 'inside this period' : 'with the first request'}, so the
            earlier minutes are not covered.
          </Note>
        )
      }
      sections={(report) =>
        healthSections(report, {
          api,
          window,
          onWindowChange: (next) =>
            void navigate({
              search: next === DEFAULT_HEALTH_WINDOW ? {} : { window: next },
              replace: true,
              resetScroll: false,
            }),
        })
      }
      wide
      loading="Loading telemetry health…"
      failed={<LoadFailed what="telemetry health" query={query} />}
      notFound={<StateView state="not_found" message="Telemetry health is not available." />}
    />
  )
}
