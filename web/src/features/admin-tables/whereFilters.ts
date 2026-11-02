import { z } from 'zod'

export const OPERATORS = ['eq', 'ne', 'gt', 'ge', 'lt', 'le'] as const
export type Operator = (typeof OPERATORS)[number]

export const OPERATOR_LABELS: Record<Operator, string> = {
  eq: '= (equals / in)',
  ne: '≠ (not equals / not in)',
  gt: '> (greater than)',
  ge: '≥ (greater or equal)',
  lt: '< (less than)',
  le: '≤ (less or equal)',
}

export interface FilterRow {
  column: string
  operator: Operator
  values: string
}

export interface DateRange {
  column: string
  from: string
  to: string
}

export interface FilterDraft {
  rows: FilterRow[]
  range: DateRange
  rawOnly: boolean
}

const StoredFilters = z.array(
  z.object({
    column: z.string().optional(),
    operator: z.string().optional(),
    values: z.array(z.union([z.string(), z.number(), z.boolean()])).optional(),
  }),
)

export const EMPTY_RANGE: DateRange = { column: '', from: '', to: '' }

const isOperator = (value: unknown): value is Operator =>
  typeof value === 'string' && (OPERATORS as readonly string[]).includes(value)

const splitValues = (raw: string) =>
  raw
    .split(',')
    .map((value) => value.trim())
    .filter(Boolean)

export function draftFromJson(raw: string): FilterDraft {
  const text = raw.trim()
  const empty = { rows: [], range: EMPTY_RANGE, rawOnly: false }
  if (!text) return empty
  let parsed: unknown
  try {
    parsed = JSON.parse(text)
  } catch {
    return { ...empty, rawOnly: true }
  }
  const filters = StoredFilters.safeParse(parsed)
  if (!filters.success) return { ...empty, rawOnly: true }
  const rows = filters.data.map((filter) => {
    const list = (filter.values ?? []).map(String)
    return {
      column: filter.column ?? '',
      operator: isOperator(filter.operator) ? filter.operator : 'eq',
      values: list.join(', '),
      comma:
        list.some((value) => value.includes(',')) ||
        !filter.column?.trim() ||
        !list.some((value) => value.trim()),
    }
  })
  if (rows.some((row) => row.comma)) return { ...empty, rawOnly: true }
  return {
    rows: rows.map(({ column, operator, values }) => ({ column, operator, values })),
    range: EMPTY_RANGE,
    rawOnly: false,
  }
}

export function jsonFromDraft(draft: Pick<FilterDraft, 'rows' | 'range'>): string {
  const filters = draft.rows.flatMap((row) => {
    const column = row.column.trim()
    const values = splitValues(row.values)
    return column && values.length ? [{ column, operator: row.operator, values }] : []
  })
  const column = draft.range.column.trim()
  if (column && draft.range.from.trim())
    filters.push({ column, operator: 'ge', values: [draft.range.from.trim()] })
  if (column && draft.range.to.trim())
    filters.push({ column, operator: 'le', values: [draft.range.to.trim()] })
  return filters.length ? JSON.stringify(filters) : ''
}
