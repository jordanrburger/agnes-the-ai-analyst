import type { ExpectedResult, ParamDeclaration, Tolerance } from './types'

export const OWNER_FACET_VALUE = 'Mine'

export const STATE_VIEWS = [
  { id: 'all', label: 'All' },
  { id: 'certified', label: 'Certified' },
  { id: 'stale', label: 'Stale' },
  { id: 'uncertified', label: 'Not certified' },
] as const

export type StateTone = 'green' | 'amber-inverse' | 'gray-inverse'

export function stateBadge(state: string): { label: string; color: StateTone } {
  if (state === 'certified') return { label: 'Certified', color: 'green' }
  if (state === 'stale') return { label: 'Stale', color: 'amber-inverse' }
  return { label: 'Not certified', color: 'gray-inverse' }
}

export function staleReason(reason: string | null | undefined): string {
  if (reason === 'definition_changed') return 'The query changed since it was certified.'
  if (reason === 'owner_changed') return 'The owner changed since it was certified.'
  return ''
}

export function fmtTime(value: string | null | undefined): string {
  if (!value) return ''
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString()
}

export function declarationsOf(raw: readonly Record<string, unknown>[]): ParamDeclaration[] {
  return raw.flatMap((item) =>
    typeof item.name === 'string' && typeof item.type === 'string'
      ? [item as unknown as ParamDeclaration]
      : [],
  )
}

export function describeDeclaration(spec: ParamDeclaration): string {
  const parts = [spec.type, spec.required === false ? 'optional' : 'required']
  if (spec.default != null) parts.push(`default ${JSON.stringify(spec.default)}`)
  if (spec.allowed) parts.push(`one of ${spec.allowed.map((v) => JSON.stringify(v)).join(', ')}`)
  if (spec.min != null) parts.push(`min ${String(spec.min)}`)
  if (spec.max != null) parts.push(`max ${String(spec.max)}`)
  return parts.join(', ')
}

export type Parsed<T> = { ok: true; value: T } | { ok: false; error: string }

export function toParamValue(spec: ParamDeclaration, text: string): Parsed<unknown> {
  if (spec.type === 'int' || spec.type === 'float') {
    const value = Number(text)
    if (text.trim() === '' || !Number.isFinite(value)) {
      return { ok: false, error: `${spec.name} must be a number.` }
    }
    if (spec.type === 'int' && !Number.isInteger(value)) {
      return { ok: false, error: `${spec.name} must be a whole number.` }
    }
    if (spec.type === 'int' && !Number.isSafeInteger(value)) {
      return {
        ok: false,
        error: `${spec.name} must be a whole number between -9007199254740991 and 9007199254740991.`,
      }
    }
    return { ok: true, value }
  }
  if (spec.type === 'bool') {
    if (text !== 'true' && text !== 'false') {
      return { ok: false, error: `${spec.name} must be true or false.` }
    }
    return { ok: true, value: text === 'true' }
  }
  return { ok: true, value: text }
}

export function buildReferenceParams(
  specs: readonly ParamDeclaration[],
  values: Readonly<Record<string, string>>,
): Parsed<Record<string, unknown>> {
  const out: Record<string, unknown> = {}
  for (const spec of specs) {
    const text = values[spec.name] ?? ''
    if (text === '') {
      if (spec.required !== false && spec.default == null) {
        return { ok: false, error: `${spec.name} is required.` }
      }
      continue
    }
    const parsed = toParamValue(spec, text)
    if (!parsed.ok) return parsed
    out[spec.name] = parsed.value
  }
  return { ok: true, value: out }
}

export function parseExpectedResult(text: string): Parsed<ExpectedResult> {
  let raw: unknown
  try {
    raw = JSON.parse(text)
  } catch {
    return { ok: false, error: 'The expected result is not valid JSON.' }
  }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    return { ok: false, error: 'The expected result must be an object with columns and rows.' }
  }
  const { columns, rows } = raw as { columns?: unknown; rows?: unknown }
  if (
    !Array.isArray(columns) ||
    columns.length === 0 ||
    !columns.every((c) => typeof c === 'string' && c !== '')
  ) {
    return { ok: false, error: 'columns must be a non-empty list of column names.' }
  }
  if (!Array.isArray(rows) || !rows.every((row) => Array.isArray(row))) {
    return { ok: false, error: 'rows must be a list of rows, each a list of values.' }
  }
  const bad = (rows as unknown[][]).findIndex((row) => row.length !== columns.length)
  if (bad !== -1) {
    return {
      ok: false,
      error: `Row ${bad + 1} has ${(rows as unknown[][])[bad]!.length} values but there are ${columns.length} columns.`,
    }
  }
  return { ok: true, value: { columns: columns as string[], rows: rows as unknown[][] } }
}

export function parseTolerance(abs: string, rel: string): Parsed<Tolerance> {
  const out: Tolerance = {}
  for (const [key, text] of [
    ['abs', abs],
    ['rel', rel],
  ] as const) {
    if (text.trim() === '') continue
    const value = Number(text)
    if (!Number.isFinite(value) || value < 0) {
      return {
        ok: false,
        error:
          key === 'abs'
            ? 'The allowed absolute difference must be a number that is not negative.'
            : 'The allowed relative difference must be a percentage that is not negative.',
      }
    }
    out[key] = key === 'rel' ? value / PERCENT : value
  }
  return { ok: true, value: out }
}

const PERCENT = 100

export function toleranceText(
  tolerance: { abs?: unknown; rel?: unknown } | null | undefined,
): string {
  const parts: string[] = []
  const abs = Number(tolerance?.abs ?? 0)
  const rel = Number(tolerance?.rel ?? 0)
  if (abs > 0) parts.push(`${abs} absolute`)
  if (rel > 0) parts.push(`${relativeToPercent(rel)}%`)
  return parts.length > 0 ? parts.join(' or ') : 'Exact match'
}

export function relativeToPercent(rel: number): string {
  return String(Number((rel * PERCENT).toPrecision(12)))
}

export interface MismatchDiff {
  kind?: string
  expected_rows?: number
  actual_rows?: number
  mismatched_rows?: number
  expected_columns?: string[]
  actual_columns?: string[]
  differences?: { row: number; column: string; expected: unknown; actual: unknown }[]
  missing_rows?: unknown[][]
  unexpected_rows?: unknown[][]
  missing_count?: number
  unexpected_count?: number
}

const show = (value: unknown) => (typeof value === 'string' ? value : JSON.stringify(value))

export function diffLines(diff: MismatchDiff): string[] {
  const lines: string[] = []
  if (diff.kind === 'columns') {
    lines.push(`Expected columns: ${(diff.expected_columns ?? []).join(', ')}`)
    lines.push(`Actual columns: ${(diff.actual_columns ?? []).join(', ')}`)
    return lines
  }
  if (diff.expected_rows !== undefined && diff.actual_rows !== undefined) {
    lines.push(`Expected ${diff.expected_rows} rows, the query returned ${diff.actual_rows}.`)
  }
  for (const d of diff.differences ?? []) {
    lines.push(`Row ${d.row + 1}, ${d.column}: expected ${show(d.expected)}, got ${show(d.actual)}`)
  }
  if (diff.missing_count)
    lines.push(`${diff.missing_count} expected row(s) missing from the result:`)
  for (const row of diff.missing_rows ?? []) lines.push(`  ${show(row)}`)
  if (diff.unexpected_count) lines.push(`${diff.unexpected_count} unexpected row(s) in the result:`)
  for (const row of diff.unexpected_rows ?? []) lines.push(`  ${show(row)}`)
  return lines
}
