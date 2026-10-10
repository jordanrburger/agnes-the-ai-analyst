import { createFileRoute } from '@tanstack/react-router'
import { useAppToast } from '../../components/Toaster'
import { IndexPage } from '../../patterns'
import { useCertificationQueue } from '../../features/metrics/useCertificationQueue'
import { METRICS_PATH } from '../../features/metrics/url'

export const Route = createFileRoute('/metric-catalog/requests')({
  component: CertificationRequestsRoute,
})

function CertificationRequestsRoute() {
  const { api } = Route.useRouteContext()
  const toast = useAppToast()
  const queue = useCertificationQueue(api, true, toast)

  return (
    <IndexPage
      header={{
        eyebrow: 'Semantic layer',
        title: 'Certification requests',
        subtitle: 'Open requests, most wanted first.',
        back: { href: METRICS_PATH, label: 'Metrics' },
      }}
      query={queue.query}
      body={{
        columns: queue.columns,
        rowKey: (row) => row.id,
        rowActions: queue.rowActions,
        onRowActivate: queue.onRowActivate,
        messages: {
          loading: 'Loading…',
          empty: <p>No open certification requests.</p>,
          failed: queue.query.error ? 'Failed to load: ' + queue.query.error.message : undefined,
        },
      }}
    >
      {queue.dialog}
    </IndexPage>
  )
}
