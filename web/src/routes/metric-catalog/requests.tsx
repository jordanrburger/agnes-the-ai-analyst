import { createFileRoute } from '@tanstack/react-router'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import { IndexPage } from '../../patterns'
import { useCertificationQueue } from '../../features/metrics/useCertificationQueue'
import { DefinitionsTabs } from '../../features/metrics/DefinitionsTabs'
import { METRICS_PATH } from '../../features/metrics/url'
import { useUrlSearchTerm } from '../../patterns/listState'

export const Route = createFileRoute('/metric-catalog/requests')({
  component: CertificationRequestsRoute,
})

function CertificationRequestsRoute() {
  const { api } = Route.useRouteContext()
  const queue = useCertificationQueue(api, true, toast)
  const { term, setTerm } = useUrlSearchTerm()

  return (
    <IndexPage
      tabs={<DefinitionsTabs active="metrics" />}
      header={{
        eyebrow: 'Semantic layer',
        title: 'Certification requests',
        subtitle: 'Open requests, most wanted first.',
        back: { href: METRICS_PATH, label: 'Metrics' },
      }}
      query={queue.query}
      search={{
        label: 'Filter requests',
        placeholder: 'Filter requests…',
        value: term,
        onChange: setTerm,
        searchText: (row) => [
          row.id,
          row.question,
          row.metric_id ?? '',
          row.certified_query_id ?? '',
          row.requester_email ?? '',
        ],
      }}
      body={{
        columns: queue.columns,
        rowKey: (row) => row.id,
        rowActions: queue.rowActions,
        onRowActivate: queue.onRowActivate,
        messages: {
          loading: 'Loading…',
          empty: <p>No open certification requests.</p>,
          nothingFound: <p>No request matches the filter.</p>,
          failed: queue.query.error ? 'Failed to load: ' + queue.query.error.message : undefined,
        },
      }}
    >
      {queue.dialog}
    </IndexPage>
  )
}
