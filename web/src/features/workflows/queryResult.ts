import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { isObj } from './present'

export const SHOWN_ROWS = 20

export interface QueryResult {
  columns: string[]
  rows: unknown[][]
  truncated: boolean
}

export function queryResultOf(value: unknown): QueryResult | null {
  if (!isObj(value)) return null
  const { columns, rows, row_count: count, truncated, sources } = value
  if (!Array.isArray(columns) || columns.some((column) => typeof column !== 'string')) return null
  if (!Array.isArray(rows) || rows.some((row) => !Array.isArray(row))) return null
  if (typeof count !== 'number' || !Array.isArray(sources)) return null
  return { columns: columns as string[], rows: rows as unknown[][], truncated: truncated === true }
}

export function rowsCaption(result: QueryResult): string {
  const total = result.rows.length
  const all = result.truncated
    ? `${pluralize(total, 'row')}, cut short at the limit`
    : pluralize(total, 'row')
  if (total <= SHOWN_ROWS) return all
  return `${all} · the first ${formatNumber(SHOWN_ROWS)} shown`
}
