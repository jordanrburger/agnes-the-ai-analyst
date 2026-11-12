import type { StripFact } from '../../patterns'

export interface TableShape {
  grain?: string | null
  platforms: string[]
  partition_col?: string | null
  history?: string | null
}

export function shapeFacts(table: TableShape): StripFact[] {
  return [
    ...(table.grain ? [{ label: 'Grain', value: table.grain }] : []),
    ...(table.history ? [{ label: 'History', value: table.history }] : []),
    ...(table.partition_col
      ? [{ label: 'Partition', value: <code>{table.partition_col}</code> }]
      : []),
    ...(table.platforms.length > 0
      ? [{ label: 'Source system', value: table.platforms.join(' · ') }]
      : []),
  ]
}
