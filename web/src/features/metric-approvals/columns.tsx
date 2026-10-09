import { Badge, Link } from '@keboola/design'
import type { MouseEvent } from 'react'
import type { Column } from '../../patterns'
import { approverLabel, fmtTime, stateBadge } from './state'
import type { MetricApprovalRow } from './types'

const BASE_PATH = '/metric-approvals'

export function metricTitle(row: MetricApprovalRow): string {
  return row.display_name || row.name || row.metric_id
}

export function StateBadge({ state }: { state: string }) {
  const { label, color } = stateBadge(state)
  return (
    <Badge variant="pill" color={color} data-state={state}>
      {label}
    </Badge>
  )
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function metricColumns(
  onOpen: (row: MetricApprovalRow) => void,
): Column<MetricApprovalRow>[] {
  return [
    {
      id: 'metric',
      header: 'Metric',
      cell: (row) => (
        <Link
          href={`${BASE_PATH}?metric=${encodeURIComponent(row.metric_id)}`}
          onClick={(event) => {
            if (!isPlainClick(event)) return
            event.preventDefault()
            onOpen(row)
          }}
        >
          {metricTitle(row)}
        </Link>
      ),
    },
    {
      id: 'owner',
      header: 'Owner',
      cell: (row) => row.approval.owner?.email ?? row.approval.owner?.user_id ?? 'No owner',
    },
    {
      id: 'state',
      header: 'State',
      cell: (row) => <StateBadge state={row.approval.state} />,
    },
    {
      id: 'approved',
      header: 'Approved by / at',
      cell: (row) =>
        row.approval.approved_at
          ? `${approverLabel(row.approval)} · ${fmtTime(row.approval.approved_at)}`
          : '',
    },
  ]
}
