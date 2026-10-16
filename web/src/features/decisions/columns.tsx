import { Badge } from '@keboola/design'
import type { MouseEvent } from 'react'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { statusBadge } from './status'
import { decisionPath, type Decision } from './types'

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function DecisionStatusBadge({ row }: { row: Pick<Decision, 'binding' | 'status'> }) {
  const { label, color } = statusBadge(row)
  return (
    <Badge variant="pill" color={color} data-status={row.status}>
      {label}
    </Badge>
  )
}

export function decisionColumns(onOpen: (row: Decision) => void): Column<Decision>[] {
  return [
    {
      id: 'title',
      header: 'Decision',
      cell: (row) => (
        <AppLink
          href={decisionPath(row.id)}
          onClick={(event) => {
            if (!isPlainClick(event)) return
            event.preventDefault()
            onOpen(row)
          }}
        >
          {row.title}
        </AppLink>
      ),
    },
    { id: 'status', header: 'Status', cell: (row) => <DecisionStatusBadge row={row} /> },
    { id: 'decided_by', header: 'Decided by', cell: (row) => row.decided_by_name },
    { id: 'decided_at', header: 'Decided', cell: (row) => <Timestamp value={row.decided_at} /> },
  ]
}
