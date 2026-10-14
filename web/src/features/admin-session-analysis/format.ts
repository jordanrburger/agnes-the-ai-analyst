const number = new Intl.NumberFormat('en-US')
const dayLabel = new Intl.DateTimeFormat('en-US', {
  month: 'short',
  day: 'numeric',
  timeZone: 'UTC',
})
const dateTime = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeStyle: 'short' })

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

export function fmtDay(iso: string | null | undefined): string {
  return iso ? dayLabel.format(new Date(iso)) : '—'
}

export function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : dateTime.format(date)
}

export function fmtAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return 'never'
  const secs = Math.max(0, (now - new Date(iso).getTime()) / 1000)
  if (secs < 90) return 'just now'
  if (secs < 5400) return `${Math.round(secs / 60)}m ago`
  if (secs < 172800) return `${Math.round(secs / 3600)}h ago`
  return `${Math.round(secs / 86400)}d ago`
}

export function fmtDistance(value: number | null | undefined): string {
  return value == null ? '—' : value.toFixed(3)
}

export function humanize(value: string | null | undefined, fallback = 'unclassified'): string {
  return value ? value.replace(/_/g, ' ') : fallback
}

export function plural(count: number, one: string, other: string): string {
  return `${fmtN(count)} ${count === 1 ? one : other}`
}
