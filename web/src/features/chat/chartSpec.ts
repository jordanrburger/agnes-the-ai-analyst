import type { ResultRow } from './toolText'

export type AnswerChartKind = 'bar' | 'stacked' | 'line' | 'area' | 'pie'

export interface AnswerChartSpec {
  kind: AnswerChartKind
  title: string
  xKey: string
  series: string[]
  data: Record<string, string | number>[]
  rows: ResultRow[]
  columns: string[]
  unit: 'amount' | 'percent' | 'count' | null
  colors?: Readonly<Record<string, number>>
}

const KINDS: Readonly<Record<string, AnswerChartKind>> = {
  'bar chart': 'bar',
  'grouped bar chart': 'bar',
  'stacked bar chart': 'stacked',
  'line chart': 'line',
  'area chart': 'area',
  'pie chart': 'pie',
}

const MAX_SERIES = 8

const FENCE = /^\s*(`{3,}|~{3,})(flint|flint-chart)[^\n]*\n([\s\S]*?)\n\1\s*$/

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const field = (encodings: Record<string, unknown>, channel: string): string | null => {
  const value = encodings[channel]
  return isRecord(value) && typeof value.field === 'string' ? value.field : null
}

const cell = (value: unknown): string | number | null =>
  typeof value === 'number' && Number.isFinite(value)
    ? value
    : typeof value === 'string'
      ? value
      : null

const numberOf = (value: unknown): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))
    return Number(value)
  return null
}

const UNITS: Readonly<Record<string, AnswerChartSpec['unit']>> = {
  Amount: 'amount',
  Percentage: 'percent',
  Count: 'count',
  Quantity: 'count',
}

export const chartSpecOf = (code: string): AnswerChartSpec | null => {
  let parsed: unknown
  try {
    parsed = JSON.parse(code)
  } catch {
    return null
  }
  if (!isRecord(parsed) || !isRecord(parsed.data) || !isRecord(parsed.chart_spec)) return null
  const values = parsed.data.values
  const spec = parsed.chart_spec
  if (!Array.isArray(values) || values.length === 0 || !values.every(isRecord)) return null
  const kind = typeof spec.chartType === 'string' ? KINDS[spec.chartType.toLowerCase()] : undefined
  const encodings = isRecord(spec.encodings) ? spec.encodings : {}
  if (!kind) return null
  const title = typeof spec.title === 'string' ? spec.title : ''
  const semantic = isRecord(parsed.semantic_types) ? parsed.semantic_types : {}
  const rows = values as Record<string, unknown>[]
  const color = field(encodings, 'color')
  if (kind === 'pie') {
    const value = field(encodings, 'size') ?? field(encodings, 'y') ?? field(encodings, 'theta')
    const name = color ?? field(encodings, 'x')
    if (!value || !name) return null
    const data = rows.flatMap((row) => {
      const amount = numberOf(row[value])
      const label = cell(row[name])
      return amount === null || label === null ? [] : [{ [name]: String(label), [value]: amount }]
    })
    if (data.length === 0) return null
    const unitType = semantic[value]
    return {
      kind,
      title,
      xKey: name,
      series: [value],
      data,
      rows: data,
      columns: [name, value],
      unit: typeof unitType === 'string' ? (UNITS[unitType] ?? null) : null,
    }
  }
  const x = field(encodings, 'x')
  const y = field(encodings, 'y')
  if (!x || !y) return null
  const unitType = semantic[y]
  const unit = typeof unitType === 'string' ? (UNITS[unitType] ?? null) : null
  const base = { kind, title, unit }
  if (!color) {
    const data = rows.flatMap((row) => {
      const label = cell(row[x])
      const amount = numberOf(row[y])
      return label === null || amount === null ? [] : [{ [x]: label, [y]: amount }]
    })
    if (data.length === 0) return null
    return { ...base, xKey: x, series: [y], data, rows: data, columns: [x, y] }
  }
  const order: string[] = []
  const series: string[] = []
  const wide = new Map<string, Record<string, string | number>>()
  for (const row of rows) {
    const label = cell(row[x])
    const group = cell(row[color])
    const amount = numberOf(row[y])
    if (label === null || group === null || amount === null) continue
    const key = String(label)
    const name = String(group)
    if (!series.includes(name)) series.push(name)
    if (!wide.has(key)) {
      order.push(key)
      wide.set(key, { [x]: label })
    }
    const entry = wide.get(key)
    if (entry) entry[name] = (typeof entry[name] === 'number' ? entry[name] : 0) + amount
  }
  if (series.length === 0 || series.length > MAX_SERIES) return null
  const data = order.flatMap((key) => {
    const entry = wide.get(key)
    return entry ? [entry] : []
  })
  return {
    ...base,
    xKey: x,
    series,
    data,
    rows: rows.flatMap((row) => {
      const label = cell(row[x])
      const group = cell(row[color])
      const amount = numberOf(row[y])
      return label === null || group === null || amount === null
        ? []
        : [{ [x]: label, [color]: group, [y]: amount }]
    }),
    columns: [x, color, y],
  }
}

export interface ChartPiece {
  kind: 'chart'
  spec: AnswerChartSpec
}

export const fencedChartOf = (block: string): AnswerChartSpec | null => {
  const match = FENCE.exec(block)
  return match?.[3] ? chartSpecOf(match[3]) : null
}

const ANY_FENCE = /(^|\n)(`{3,}|~{3,})(flint|flint-chart)[^\n]*\n[\s\S]*?\n\2(?=\s*(\n|$))/g

export type AnswerPiece = { kind: 'text'; text: string } | ChartPiece

export const answerPieces = (text: string): AnswerPiece[] => {
  const pieces: AnswerPiece[] = []
  let at = 0
  for (const match of text.matchAll(ANY_FENCE)) {
    const start = (match.index ?? 0) + (match[1]?.length ?? 0)
    const end = (match.index ?? 0) + match[0].length
    const spec = fencedChartOf(text.slice(start, end))
    if (!spec) continue
    const before = text.slice(at, start)
    if (before.trim()) pieces.push({ kind: 'text', text: before })
    pieces.push({ kind: 'chart', spec })
    at = end
  }
  const rest = text.slice(at)
  if (rest.trim() || pieces.length === 0) pieces.push({ kind: 'text', text: rest })
  return pieces
}
