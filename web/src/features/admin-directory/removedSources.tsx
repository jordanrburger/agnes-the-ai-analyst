import { ResourceName, Timestamp, type Column } from '../../patterns'
import type { RemovedDirectorySource } from './api'

export interface RemovedRow {
  key: string
  name: string
  removedAt: string | null
}

export function removedRows(removed: readonly RemovedDirectorySource[]): RemovedRow[] {
  return removed.map((row) => ({
    key: row.source,
    name: row.source,
    removedAt: row.removed_at ?? null,
  }))
}

export const REMOVED_META =
  'A removal is kept in the source’s history. Open History and revert it to bring the source back.'

export function removedColumns(): Column<RemovedRow>[] {
  return [
    {
      id: 'source',
      header: 'Source',
      cell: (row) => <ResourceName title={row.name} meta="removed" />,
    },
    {
      id: 'removed',
      header: 'Removed',
      cell: (row) => (row.removedAt ? <Timestamp value={row.removedAt} /> : null),
      col: { width: '260px' },
    },
  ]
}
