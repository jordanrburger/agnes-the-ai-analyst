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

export const INCOMPLETE_FILTER_MESSAGE = 'Every filter needs a column and at least one value.'

export const EMPTY_RANGE: DateRange = { column: '', from: '', to: '' }

const isOperator = (value: unknown): value is Operator =>
  typeof value === 'string' && (OPERATORS as readonly string[]).includes(value)

const splitValues = (raw: string) =>
  raw
    .split(',')
    .map((value) => value.trim())
    .filter(Boolean)

const canonical = (value: unknown): string =>
  Array.isArray(value)
    ? `[${value.map(canonical).join(',')}]`
    : value !== null && typeof value === 'object'
      ? `{${Object.keys(value)
          .sort()
          .map(
            (key) => `${JSON.stringify(key)}:${canonical((value as Record<string, unknown>)[key])}`,
          )
          .join(',')}}`
      : JSON.stringify(value)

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
  const rows = filters.data.map((filter) => ({
    column: filter.column ?? '',
    operator: isOperator(filter.operator) ? filter.operator : 'eq',
    values: (filter.values ?? []).map(String).join(', '),
  }))
  const complete = rows.every((row) => row.column.trim() && splitValues(row.values).length)
  const rebuilt = jsonFromDraft({ rows, range: EMPTY_RANGE })
  const lossless = canonical(rebuilt ? JSON.parse(rebuilt) : []) === canonical(parsed)
  if (!complete || !lossless) return { ...empty, rawOnly: true }
  return { rows, range: EMPTY_RANGE, rawOnly: false }
}

export function jsonFromDraft(draft: Pick<FilterDraft, 'rows' | 'range'>): string {
  const filters: { column: string; operator: Operator; values: string[] }[] = draft.rows.map(
    (row) => ({
      column: row.column.trim(),
      operator: row.operator,
      values: splitValues(row.values),
    }),
  )
  const column = draft.range.column.trim()
  if (draft.range.from.trim())
    filters.push({ column, operator: 'ge', values: [draft.range.from.trim()] })
  if (draft.range.to.trim())
    filters.push({ column, operator: 'le', values: [draft.range.to.trim()] })
  return filters.length ? JSON.stringify(filters) : ''
}

export function filtersProblem(raw: string): string | null {
  if (!raw.trim()) return null
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    return null
  }
  if (!Array.isArray(parsed)) return null
  const incomplete = parsed.some((filter: unknown) => {
    if (!filter || typeof filter !== 'object') return false
    const { column, values } = filter as { column?: unknown; values?: unknown }
    return (
      typeof column !== 'string' || !column.trim() || !Array.isArray(values) || values.length === 0
    )
  })
  return incomplete ? INCOMPLETE_FILTER_MESSAGE : null
}
