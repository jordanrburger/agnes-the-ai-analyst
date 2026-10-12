import { createFileRoute, useRouterState } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useAppToast } from '../../components/Toaster'
import { DetailPage, StateView, type DetailSection } from '../../patterns'
import {
  MetricReference,
  type MetricReferenceBlock,
} from '../../features/certified-queries/MetricReference'
import { LinkedQueries } from '../../features/certified-queries/LinkedQueries'
import { metricsApi } from '../../features/metrics/api'
import { ApprovalSection } from '../../features/metrics/ApprovalSection'
import { certificationApi } from '../../features/metrics/certificationApi'
import { RequestCertification } from '../../features/metrics/RequestCertification'
import { StateBadge, metricTitle } from '../../features/metrics/columns'
import { DefinitionSection } from '../../features/metrics/DefinitionSection'
import { LeaveGuard } from '../../features/metrics/LeaveGuard'
import type { MetricRow } from '../../features/metrics/types'
import { chatSessionId } from '../../features/semantic-model-overview/links'
import { METRICS_PATH, metricIdFromHref } from '../../features/metrics/url'

export const Route = createFileRoute('/metric-catalog/$')({
  component: MetricDetailRoute,
})

function MetricDetailRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => metricsApi(api), [api])
  const certification = useMemo(() => certificationApi(api), [api])
  const toast = useAppToast()
  const href = useRouterState({ select: (state) => state.location.href })
  const metricId = metricIdFromHref(href)
  const fromChat = chatSessionId(
    new URLSearchParams(href.split('?', 2)[1]?.split('#', 1)[0]).get('from_chat'),
  )
  const [dirty, setDirty] = useState(false)

  const query = useQuery({
    queryKey: ['metrics', 'detail', metricId],
    queryFn: () => client.detail(metricId),
  })

  const sections = (row: MetricRow): DetailSection[] => [
    { id: 'definition', title: 'Definition', body: <DefinitionSection row={row} /> },
    {
      id: 'approval',
      title: 'Approval',
      badges: row.approval ? <StateBadge state={row.approval.state} /> : undefined,
      body:
        row.approval && row.capabilities ? (
          <ApprovalSection
            api={api}
            client={client}
            metric={{ id: row.id, label: metricTitle(row), grain: row.grain }}
            approval={row.approval}
            capabilities={row.capabilities}
            onDirtyChange={setDirty}
            toast={toast}
          />
        ) : null,
    },
    ...(row.approval?.reference
      ? [
          {
            id: 'reference',
            title: 'Certified reference',
            body: <MetricReference reference={row.approval.reference as MetricReferenceBlock} />,
          },
        ]
      : []),
    {
      id: 'certified-queries',
      title: 'Certified queries',
      body: <LinkedQueries api={api} metricId={row.id} />,
    },
    ...(row.approval?.state === 'none'
      ? [
          {
            id: 'certification',
            title: 'Certification',
            body: (
              <RequestCertification
                client={certification}
                metric={{ id: row.id, label: metricTitle(row) }}
                toast={toast}
              />
            ),
          },
        ]
      : []),
  ]

  return (
    <DetailPage<MetricRow>
      query={query}
      header={(row) => ({
        eyebrow: 'Metric',
        title: metricTitle(row),
        subtitle: row.id,
        back: fromChat
          ? { href: `/chat?session=${encodeURIComponent(fromChat)}`, label: 'Conversation' }
          : { href: METRICS_PATH, label: 'Metrics' },
      })}
      sections={sections}
      loading="Loading…"
      failed={<StateView state="failed" message="Failed to load this metric." />}
      notFound={
        <StateView state="not_found" message="This metric does not exist or you cannot read it." />
      }
    >
      <LeaveGuard dirty={dirty} />
    </DetailPage>
  )
}
