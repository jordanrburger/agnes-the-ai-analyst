import { Link } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { Note, StateView } from '../../patterns'
import { certifiedQueriesApi } from './api'
import { StateBadge } from './columns'
import { certifiedQueryPath } from './url'

export function LinkedQueries({ api, metricId }: { api: ApiClient; metricId: string }) {
  const query = useQuery({
    queryKey: ['certified-queries', 'metric', metricId],
    queryFn: () => certifiedQueriesApi(api).forMetric(metricId),
  })
  if (query.isPending) return <StateView state="loading" message="Loading…" />
  if (query.isError) {
    return <Note tone="neutral">Certified queries are not available on this instance.</Note>
  }
  if (query.data.length === 0) {
    return <p>No certified query answers a question about this metric yet.</p>
  }
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
      {query.data.map((row) => (
        <li key={row.id} className="tw:flex tw:items-center tw:gap-2">
          <Link href={certifiedQueryPath(row.slug)}>{row.title}</Link>
          <StateBadge state={row.certification.state} />
        </li>
      ))}
    </ul>
  )
}
