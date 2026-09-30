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
  return basePath + '?report=' + encodeURIComponent(issueRef(row))
}

function statusBadge(row: IssueQueueRow) {
  const label =
    row.status === 'resolved'
      ? 'Resolved'
      : row.status === 'awaiting_customer'
        ? 'Waiting on reporter'
        : 'Open'
  const accent =
    row.status === 'resolved' ? 'success' : row.status === 'awaiting_customer' ? 'info' : 'warn'
  return (
    <>
      <span className={'badge badge--' + accent}>{label}</span>
      {row.external_error && (
        <span className="badge badge--danger" title={row.external_error}>
          Parked
        </span>
      )}
    </>
  )
}

export interface IssueColumnsOptions {
  basePath: string
  showReporter?: boolean
}

export function issueColumns(
  showCategory: boolean,
  { basePath, showReporter = true }: IssueColumnsOptions,
): Column<IssueQueueRow>[] {
  const columns: Column<IssueQueueRow>[] = [
    { id: 'id', header: 'ID', cell: (r) => issueRef(r) },
    {
      id: 'title',
      header: 'Title',
      className: 'iss-title-cell',
      cell: (r) => <a href={issueDetailHref(r, basePath)}>{r.title || ''}</a>,
    },
  ]
  if (showReporter) {
    columns.push({
      id: 'reporter',
      header: 'Reporter',
      className: 'iss-reporter-cell',
      cell: (r) => r.created_by_email || r.created_by || '—',
    })
  }
  if (showCategory) {
    columns.push({ id: 'category', header: 'Category', cell: (r) => r.external_category || '' })
  }
  columns.push(
    { id: 'status', header: 'Status', cell: statusBadge },
    { id: 'updated', header: 'Updated', cell: (r) => fmtTime(r.last_activity_at || r.created_at) },
    { id: 'created', header: 'Created', cell: (r) => fmtTime(r.created_at) },
  )
  return columns
}
