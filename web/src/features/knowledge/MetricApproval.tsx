import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { DetailSection } from '../../patterns'
import { toast } from '../../patterns/toast'
import { metricsApi } from '../metrics/api'
import { ApprovalSection } from '../metrics/ApprovalSection'
import { StateBadge, metricTitle } from '../metrics/columns'
import { LeaveGuard } from '../metrics/LeaveGuard'

export function useMetricApproval(api: ApiClient, metricId: string | null) {
  const client = useMemo(() => metricsApi(api), [api])
  const [dirty, setDirty] = useState(false)
  const query = useQuery({
    queryKey: ['metrics', 'detail', metricId],
    queryFn: () => client.detail(metricId!),
    enabled: metricId !== null,
  })
  const row = query.data
  const section: DetailSection | null =
    row?.approval && row.capabilities?.can_manage
      ? {
          id: 'approval',
          title: 'Approval',
          badges: <StateBadge state={row.approval.state} />,
          body: (
            <ApprovalSection
              api={api}
              client={client}
              metric={{ id: row.id, label: metricTitle(row), grain: row.grain }}
              approval={row.approval}
              capabilities={row.capabilities}
              onDirtyChange={setDirty}
              toast={toast}
            />
          ),
        }
      : null
  return { section, guard: <LeaveGuard dirty={dirty} /> }
}
