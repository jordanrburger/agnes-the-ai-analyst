import { Timestamp, type Column } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import type { DirectorySource } from './api'

export const sourceColumns: Column<DirectorySource>[] = [
  { id: 'source', header: 'Source', cell: (row) => row.source },
  {
    id: 'imported',
    header: 'Imported',
    cell: (row) => <Timestamp value={row.imported_at} />,
    col: { width: '180px' },
  },
  {
    id: 'people',
    header: 'People',
    cell: (row) => formatNumber(row.row_count),
    col: { width: '120px' },
  },
  {
    id: 'matched',
    header: 'With an account',
    cell: (row) => formatNumber(row.matched_count),
    col: { width: '160px' },
    compact: 'hide',
  },
  {
    id: 'unmatched',
    header: 'Without an account',
    cell: (row) => formatNumber(row.unmatched_count),
    col: { width: '170px' },
    compact: 'hide',
  },
]
