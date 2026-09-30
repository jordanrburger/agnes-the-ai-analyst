import type { Column } from '../../patterns/IndexBody'
import type { TableRegistryRow } from './types'

export function fmtSize(bytes: number | null | undefined): string {
  if (bytes == null || bytes === 0) return '—'
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB'
  if (bytes < 1024 * 1024 * 1024) return (bytes / 1024 / 1024).toFixed(1) + ' MB'
  return (bytes / 1024 / 1024 / 1024).toFixed(2) + ' GB'
}

export function fmtDate(s: string | null | undefined): string {
  if (!s) return '—'
  const d = new Date(s)
  if (isNaN(d.getTime())) return s
  const now = new Date()
  const diff = Math.floor((now.getTime() - d.getTime()) / 1000)
  if (diff < 60) return diff + 's ago'
  if (diff < 3600) return Math.floor(diff / 60) + 'm ago'
  if (diff < 86400) return Math.floor(diff / 3600) + 'h ago'
  return d.toLocaleDateString()
}

const REFRESH_MODE_LABEL: Record<string, string> = {
  on_change: 'when changed',
  manual: 'manual',
  always: 'every sweep',
  remote: 'live (remote)',
}

export function refreshChip(row: TableRegistryRow): string {
  const mode = row.refresh_mode || 'always'
  if (mode === 'scheduled') return row.effective_sync_schedule || row.sync_schedule || 'scheduled'
  return REFRESH_MODE_LABEL[mode] || mode
}

export function matchesFilter(row: TableRegistryRow, term: string): boolean {
  const ft = term.trim().toLowerCase()
  if (!ft) return true
  return (
    row.id.toLowerCase().includes(ft) ||
    (row.source_type || '').toLowerCase().includes(ft) ||
    (row.bucket || '').toLowerCase().includes(ft)
  )
}

const STATUS_PILL_CLASS: Record<string, string> = {
  ok: 'status-ok',
  error: 'status-error',
  running: 'status-running',
  skipped: 'status-skipped',
}

function statusPillClass(status: string): string {
  return STATUS_PILL_CLASS[status] || 'status-pending'
}

export const SYNC_COLUMNS: Column<TableRegistryRow>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (row) => (
      <a className="sync-name" href="/admin/tables">
        {row.id}
      </a>
    ),
  },
  {
    id: 'source',
    header: 'Source',
    className: 'sync-sub',
    cell: (row) => (
      <>
        {row.source_type || '—'}
        {row.bucket ? ' · ' + row.bucket : ''}
      </>
    ),
  },
  {
    id: 'status',
    header: 'Status',
    cell: (row) => (
      <span className={`status-pill ${statusPillClass(row.last_sync_status)}`}>
        {row.last_sync_status}
      </span>
    ),
  },
  {
    id: 'refresh',
    header: 'Refresh',
    className: 'sync-sub',
    cell: (row) => refreshChip(row),
  },
  {
    id: 'upstream_changed',
    header: 'Upstream changed',
    className: 'sync-sub',
    cell: (row) => fmtDate(row.upstream_changed_at),
  },
  {
    id: 'downloaded',
    header: 'Downloaded',
    className: 'sync-sub',
    cell: (row) => fmtDate(row.downloaded_at),
  },
  {
    id: 'last_checked',
    header: 'Last checked',
    className: 'sync-sub',
    cell: (row) => fmtDate(row.last_checked_at),
  },
  {
    id: 'views_rebuilt',
    header: 'Views rebuilt',
    className: 'sync-sub',
    cell: (row) => fmtDate(row.last_sync),
  },
  {
    id: 'rows',
    header: 'Rows',
    className: 'sync-num',
    cell: (row) => (row.rows != null ? Number(row.rows).toLocaleString() : '—'),
  },
  {
    id: 'size',
    header: 'Size',
    className: 'sync-num',
    cell: (row) => fmtSize(row.file_size_bytes),
  },
  {
    id: 'error',
    header: 'Error',
    cell: (row) =>
      row.last_sync_error ? (
        <span className="error-cell" title={row.last_sync_error}>
          {row.last_sync_error}
        </span>
      ) : null,
  },
]

export function hasDownloadableData(row: TableRegistryRow): boolean {
  return (row.query_mode || 'local') !== 'remote'
}

export function syncRowActions(
  row: TableRegistryRow,
  onDownload: (id: string) => void,
  busy: boolean,
) {
  if (!hasDownloadableData(row)) return '—'
  return (
    <button
      type="button"
      className="btn btn-secondary btn-sm sync-download-now"
      disabled={busy}
      onClick={() => onDownload(row.id)}
    >
      Download now
    </button>
  )
}
