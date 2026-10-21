import { createFileRoute, useRouterState } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import { DetailPage, Note, StateView, type DetailSection } from '../../patterns'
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
import { WaitingSection } from '../../features/metrics/WaitingSection'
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

  const waiting = useQuery({
    queryKey: ['metrics', 'waiting', metricId],
    queryFn: () => client.waiting(metricId),
  })
  const waitingCount = waiting.data ? waiting.data.findings.length + waiting.data.reports.length : 0

  const sections = (row: MetricRow): DetailSection[] => [
    ...(waiting.isError && waiting.data === undefined
      ? [
          {
            id: 'waiting',
            title: 'Waiting on you',
            body: (
              <Note tone="neutral">
                Could not load what waits on you for this metric. Reload the page to try again.
              </Note>
            ),
          },
        ]
      : []),
    ...(waiting.data && waitingCount > 0
      ? [
          {
            id: 'waiting',
            title: `Waiting on you (${waitingCount})`,
            body: <WaitingSection waiting={waiting.data} client={client} toast={toast} />,
          },
        ]
      : []),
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
