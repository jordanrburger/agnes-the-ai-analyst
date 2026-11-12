import { type Column, SourceCard } from '../../patterns'
import { sourceCardProps } from './model'
import type { DataSource } from './types'

export function dataSourceCard(s: DataSource) {
  return <SourceCard {...sourceCardProps(s)} />
}

export const DATA_SOURCE_COLUMNS: Column<DataSource>[] = [
  { id: 'name', header: 'Source', cell: (s) => s.name },
]
