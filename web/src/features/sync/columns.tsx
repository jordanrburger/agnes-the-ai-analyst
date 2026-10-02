import { Badge } from '@keboola/design'
import { RowActions, type Column } from '../../patterns'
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

type StatusColor = 'green-inverse' | 'red' | 'orange-inverse' | 'blue-inverse' | 'gray-inverse'

const STATUS_COLOR: Record<string, StatusColor> = {
  ok: 'green-inverse',
  error: 'red',
  running: 'orange-inverse',
  skipped: 'blue-inverse',
}

export const SYNC_COLUMNS: Column<TableRegistryRow>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (row) => (
      <a
        href="/admin/tables"
        className="tw:font-semibold tw:text-foreground tw:no-underline tw:hover:underline"
      >
        {row.id}
      </a>
    ),
  },
  {
    id: 'source',
    header: 'Source',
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
      <Badge variant="pill" color={STATUS_COLOR[row.last_sync_status] ?? 'gray-inverse'}>
        {row.last_sync_status}
      </Badge>
    ),
  },
  {
    id: 'refresh',
    header: 'Refresh',
    cell: (row) => refreshChip(row),
  },
  {
    id: 'upstream_changed',
    header: 'Upstream changed',
    cell: (row) => fmtDate(row.upstream_changed_at),
  },
  {
    id: 'downloaded',
    header: 'Downloaded',
    cell: (row) => fmtDate(row.downloaded_at),
  },
  {
    id: 'last_checked',
    header: 'Last checked',
    cell: (row) => fmtDate(row.last_checked_at),
  },
  {
    id: 'views_rebuilt',
    header: 'Views rebuilt',
    cell: (row) => fmtDate(row.last_sync),
  },
  {
    id: 'rows',
    header: 'Rows',
    cell: (row) => (row.rows != null ? Number(row.rows).toLocaleString() : '—'),
  },
  {
    id: 'size',
    header: 'Size',
    cell: (row) => fmtSize(row.file_size_bytes),
  },
  {
    id: 'error',
    header: 'Error',
    cell: (row) =>
      row.last_sync_error ? (
        <span
          className="tw:block tw:max-w-80 tw:truncate tw:text-xs tw:text-destructive"
          title={row.last_sync_error}
        >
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
    <RowActions
      actions={[{ label: 'Download now', disabled: busy, onClick: () => onDownload(row.id) }]}
    />
  )
}
