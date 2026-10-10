import { Link } from '@keboola/design'
import type { MouseEvent } from 'react'
import type { Column } from '../../patterns'
import type { IssueQueueRow } from './types'

export function fmtTime(t: string | null | undefined): string {
  if (!t) return ''
  try {
    return new Date(t).toLocaleString()
  } catch {
    return t
  }
}

export function issueRef(row: IssueQueueRow): string {
  return row.external_key || '#' + row.number
}

export function issueDetailHref(row: IssueQueueRow, basePath: string): string {
  return basePath + '?report=' + encodeURIComponent(row.id)
}

export type IssueViewer = 'admin' | 'reporter'

export function statusBadge(row: IssueQueueRow, viewer: IssueViewer) {
  const isAdmin = viewer === 'admin'
  const label =
    row.status === 'resolved'
      ? 'Resolved'
      : row.status === 'awaiting_customer'
        ? isAdmin
          ? 'Waiting on reporter'
          : 'Waiting for you'
        : 'Open'
  const accent =
    row.status === 'resolved' ? 'success' : row.status === 'awaiting_customer' ? 'info' : 'warn'
  return (
    <>
      <span className={'badge badge--' + accent}>{label}</span>
      {isAdmin && row.external_error && (
        <span className="badge badge--danger" title={row.external_error}>
          Parked
        </span>
      )}
    </>
  )
}

export interface IssueColumnsOptions {
  basePath: string
  viewer?: IssueViewer
  onOpen?: (row: IssueQueueRow) => void
}

function isPlainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey
}

export function issueColumns(
  showCategory: boolean,
  { basePath, viewer = 'admin', onOpen }: IssueColumnsOptions,
): Column<IssueQueueRow>[] {
  const columns: Column<IssueQueueRow>[] = [
    { id: 'id', header: 'ID', cell: (r) => issueRef(r) },
    {
      id: 'title',
      header: 'Title',
      className: 'iss-title-cell',
      cell: (r) => (
        <Link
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
        </Link>
      ),
    },
  ]
  if (viewer === 'admin') {
    columns.push({
      id: 'reporter',
      header: 'Reporter',
      className: 'iss-reporter-cell tw:text-sm tw:text-neutral-600',
      cell: (r) => r.created_by_email || r.created_by || '—',
    })
  }
  if (showCategory) {
    columns.push({ id: 'category', header: 'Category', cell: (r) => r.external_category || '' })
  }
  columns.push(
    { id: 'status', header: 'Status', cell: (r) => statusBadge(r, viewer) },
    { id: 'updated', header: 'Updated', cell: (r) => fmtTime(r.last_activity_at || r.created_at) },
    { id: 'created', header: 'Created', cell: (r) => fmtTime(r.created_at) },
  )
  return columns
}
