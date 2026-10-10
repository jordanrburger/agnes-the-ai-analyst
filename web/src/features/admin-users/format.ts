const DAY_MS = 86_400_000

function parse(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(
    value.includes('T') || value.includes('Z') ? value : value.replace(' ', 'T'),
  )
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDate(value: string | null | undefined): string {
  const date = parse(value)
  return date ? date.toISOString().slice(0, 10) : '—'
}

export function formatDateTime(value: string | null | undefined): string {
  const date = parse(value)
  return date ? date.toISOString().replace('T', ' ').slice(0, 16) + ' UTC' : ''
}

export function ageInDays(value: string | null | undefined, now: number): number | null {
  const date = parse(value)
  return date ? Math.floor((now - date.getTime()) / DAY_MS) : null
}

export function formatRelative(value: string | null | undefined, now: number): string {
  const date = parse(value)
  if (!date) return '—'
  const diff = Math.max(0, now - date.getTime())
  const minutes = Math.floor(diff / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  if (days < 30) return `${days}d ago`
  return formatDate(value)
}

export function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`
}

export function foldAccents(value: string): string {
  return value.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase()
}
