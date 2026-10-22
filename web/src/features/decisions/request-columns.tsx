import { Badge } from '@keboola/design'
import type { MouseEvent } from 'react'
import { AppLink, Timestamp, type Column } from '../../patterns'
import { requestPath, requestStatusBadge, type DecisionRequest } from './requests'

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function RequestStatusBadge({
  row,
}: {
  row: Pick<DecisionRequest, 'status' | 'pending_decision_id'>
}) {
  const { label, color } = requestStatusBadge(row)
  return (
    <Badge variant="pill" color={color} data-status={row.status}>
      {label}
    </Badge>
  )
}

export function requestColumns(onOpen: (row: DecisionRequest) => void): Column<DecisionRequest>[] {
  return [
    {
      id: 'question',
      header: 'Question',
      cell: (row) => (
        <AppLink
          href={requestPath(row.id)}
          onClick={(event) => {
            if (!isPlainClick(event)) return
            event.preventDefault()
            onOpen(row)
          }}
        >
          {row.question}
        </AppLink>
      ),
    },
    { id: 'status', header: 'Status', cell: (row) => <RequestStatusBadge row={row} /> },
    {
      id: 'votes',
      header: 'Asking',
      headTitle: 'People who asked for this decision',
      cell: (row) => row.votes,
    },
    { id: 'asked', header: 'Asked', cell: (row) => <Timestamp value={row.requested_at} /> },
  ]
}
