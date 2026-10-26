const number = new Intl.NumberFormat('en-US')

export function fmtN(value: number | null | undefined): string {
  return value == null ? '—' : number.format(value)
}

export function pct(part: number, whole: number): number {
  return whole ? Math.round((part / whole) * 100) : 0
}

export function fmtMoney(value: number | null | undefined): string {
  if (!value) return '—'
  return `$${value < 1 ? value.toFixed(3) : value.toFixed(2)}`
}

export function fmtTokens(value: number | null | undefined): string {
  if (!value) return '—'
  if (value >= 1e6) return `${(value / 1e6).toFixed(1)}M`
  if (value >= 1e3) return `${Math.round(value / 1e3)}k`
  return String(value)
}

export function fmtDistance(value: number | null | undefined): string {
  return value == null ? '—' : value.toFixed(3)
}

export function humanize(value: string | null | undefined, fallback = 'unclassified'): string {
  return value ? value.replace(/_/g, ' ') : fallback
}

export function placementLabel(row: {
  placement?: string | null
  category_name?: string | null
}): string {
  if (row.placement === 'probe') return 'Probe & test'
  return row.category_name ?? 'Unplaced'
}

export function plural(count: number, one: string, other: string): string {
  return `${fmtN(count)} ${count === 1 ? one : other}`
}
