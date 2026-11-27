import type { MouseEvent } from 'react'
import { AppLink, StatusMark, Timestamp, type Column } from '../../patterns'
import type { StatusTone } from '../../patterns/statusWords'
import type { IssueQueueRow } from './types'
import { PersonName } from './PersonName'
import { reporterEmail, reporterName } from './via'

export function issueRef(row: IssueQueueRow): string {
  return row.external_key ? '#' + row.number + ' · ' + row.external_key : '#' + row.number
}

export function issueDetailHref(row: IssueQueueRow, basePath: string): string {
  return basePath + (basePath.includes('?') ? '&' : '?') + 'report=' + encodeURIComponent(row.id)
}

export type IssueViewer = 'admin' | 'reporter'

export function issueStatus(
  row: IssueQueueRow,
  isAdmin: boolean,
): { tone: StatusTone; label: string } {
  if (row.status === 'resolved') return { tone: 'ready', label: 'Resolved' }
  if (row.status === 'awaiting_customer')
    return isAdmin
      ? { tone: 'draft', label: 'Waiting on reporter' }
      : { tone: 'needs-you', label: 'Waiting for your reply' }
  return { tone: isAdmin ? 'needs-you' : 'draft', label: 'Open' }
}

export function statusBadge(row: IssueQueueRow, viewer: IssueViewer) {
  const isAdmin = viewer === 'admin'
  return (
    <>
      <StatusMark {...issueStatus(row, isAdmin)} />
      {isAdmin && row.external_error && (
        <span title={row.external_error}>
          <StatusMark tone="failed" label="Parked" />
        </span>
      )}
    </>
  )
}

export interface IssueColumnsOptions {
  basePath: string
  viewer?: IssueViewer
  showTeam?: boolean
  showTicket?: boolean
  onOpen?: (row: IssueQueueRow) => void
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function issueColumns(
  showCategory: boolean,
  { basePath, viewer = 'admin', showTeam = false, showTicket = false, onOpen }: IssueColumnsOptions,
): Column<IssueQueueRow>[] {
  const columns: Column<IssueQueueRow>[] = [
    { id: 'number', header: '#', cell: (r) => '#' + r.number },
    ...(showTicket
      ? [
          {
            id: 'ticket',
            header: 'Support ticket',
            cell: (r: IssueQueueRow) => r.external_key ?? '',
          },
        ]
      : []),
    {
      id: 'title',
      header: 'Title',
      className: 'iss-title-cell',
      cell: (r) => (
        <AppLink
          href={issueDetailHref(r, basePath)}
          title={r.title || undefined}
          className="tw:block tw:max-w-md tw:truncate"
          onClick={(event) => {
            if (!onOpen || !isPlainClick(event)) return
            event.preventDefault()
            onOpen(r)
          }}
        >
          {r.title || ''}
        </AppLink>
      ),
    },
  ]
  if (viewer === 'admin') {
    columns.push({
      id: 'reporter',
      header: 'Reporter',
      className: 'iss-reporter-cell tw:text-sm tw:text-muted-foreground',
      cell: (r) => <PersonName name={reporterName(r)} email={reporterEmail(r)} />,
    })
  }
  if (showCategory) {
    columns.push({ id: 'category', header: 'Category', cell: (r) => r.external_category || '' })
  }
  if (showTeam) {
    columns.push({ id: 'team', header: 'Team', cell: (r) => r.responder?.name ?? '' })
  }
  columns.push(
    { id: 'status', header: 'Status', cell: (r) => statusBadge(r, viewer) },
    {
      id: 'updated',
      header: 'Updated',
      cell: (r) => <Timestamp value={r.last_activity_at || r.created_at} />,
    },
    { id: 'created', header: 'Created', cell: (r) => <Timestamp value={r.created_at} /> },
  )
  return columns
}
