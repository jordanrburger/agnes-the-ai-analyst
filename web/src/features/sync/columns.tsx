import { AppLink } from '../../patterns/AppLink'
import { RowActions, Timestamp, type Column } from '../../patterns'
import type { TableRegistryRow } from './types'
import { StatusMark } from '../../patterns/StatusMark'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import { formatBytes, formatNumber } from '../../patterns/numberFormat'

export function fmtSize(bytes: number | null | undefined): string {
  return bytes == null || bytes === 0 ? '—' : formatBytes(bytes)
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

export function searchText(row: TableRegistryRow): string[] {
  return [row.id, row.source_type || '', row.bucket || '']
}

function syncStatus(status: string): { tone: StatusTone; label: string } {
  if (status === 'error') return { tone: 'failed', label: 'Failed' }
  if (status === 'running') return { tone: 'running', label: 'Running' }
  if (status === 'skipped') return { tone: 'nothing-new', label: 'Skipped' }
  return { tone: 'draft', label: sentenceWord(status || 'unknown') }
}

export const SYNC_COLUMNS: Column<TableRegistryRow>[] = [
  {
    id: 'table',
    header: 'Table',
    cell: (row) => (
      <AppLink
        href="/admin/tables"
        className="tw:font-semibold tw:text-foreground tw:no-underline tw:hover:underline"
      >
        {row.id}
      </AppLink>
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
    cell: (row) =>
      row.last_sync_status === 'ok' ? (
        <span className="tw:text-muted-foreground">Synced</span>
      ) : (
        <StatusMark {...syncStatus(row.last_sync_status)} quiet />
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
    cell: (row) => <Timestamp value={row.upstream_changed_at} />,
  },
  {
    id: 'downloaded',
    header: 'Downloaded',
    cell: (row) => <Timestamp value={row.downloaded_at} />,
  },
  {
    id: 'last_checked',
    header: 'Last checked',
    cell: (row) => <Timestamp value={row.last_checked_at} />,
  },
  {
    id: 'views_rebuilt',
    header: 'Views rebuilt',
    cell: (row) => <Timestamp value={row.last_sync} />,
  },
  {
    id: 'rows',
    header: 'Rows',
    cell: (row) => (row.rows != null ? formatNumber(Number(row.rows)) : '—'),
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
