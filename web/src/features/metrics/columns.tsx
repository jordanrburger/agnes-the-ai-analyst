import { Badge, Link } from '@keboola/design'
import type { MouseEvent } from 'react'
import type { Column } from '../../patterns'
import { approverLabel, fmtTime, stateBadge } from './state'
import type { MetricRow } from './types'
import { metricPath } from './url'

export function metricTitle(row: MetricRow): string {
  return row.display_name || row.name || row.id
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
  governance: boolean,
  onOpen: (row: MetricRow) => void,
  fromChat?: string,
): Column<MetricRow>[] {
  const columns: Column<MetricRow>[] = [
    {
      id: 'metric',
      header: 'Metric',
      cell: (row) => (
        <Link
          href={metricPath(row.id) + (fromChat ? `?from_chat=${encodeURIComponent(fromChat)}` : '')}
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
      id: 'domain',
      header: 'Domain',
      cell: (row) => row.domain || '',
    },
    {
      id: 'model',
      header: 'Model',
      cell: (row) => row.model?.title ?? 'Defined directly',
    },
    {
      id: 'source',
      header: 'Source',
      cell: (row) => row.source ?? '',
    },
  ]
  if (!governance) return columns
  return [
    ...columns,
    {
      id: 'owner',
      header: 'Owner',
      cell: (row) => row.approval?.owner?.email ?? row.approval?.owner?.user_id ?? 'No owner',
    },
    {
      id: 'state',
      header: 'Approval',
      cell: (row) => (row.approval ? <StateBadge state={row.approval.state} /> : null),
    },
    {
      id: 'approved',
      header: 'Approved by / at',
      cell: (row) =>
        row.approval?.approved_at
          ? `${approverLabel(row.approval)} · ${fmtTime(row.approval.approved_at)}`
          : '',
    },
  ]
}
