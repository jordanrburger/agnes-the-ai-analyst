export function formatBytes(bytes: number | null | undefined): string | null {
  if (bytes === null || bytes === undefined || bytes <= 0) return null
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let n = bytes
  for (const unit of units) {
    if (n < 1000) return unit === 'B' ? `${Math.trunc(n)} ${unit}` : `${n.toFixed(1)} ${unit}`
    n /= 1000
  }
  return `${n.toFixed(1)} PB`
}

export function formatRows(rows: number | null | undefined): string | null {
  if (rows === null || rows === undefined) return null
  return rows.toLocaleString('en-US')
}

function parseDate(iso: string): Date | null {
  const dateOnlyMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  const d = dateOnlyMatch
    ? new Date(Number(dateOnlyMatch[1]), Number(dateOnlyMatch[2]) - 1, Number(dateOnlyMatch[3]))
    : new Date(iso)
  return isNaN(d.getTime()) ? null : d
}

export function exactDate(iso: string | null | undefined): string | null {
  const d = iso ? parseDate(iso) : null
  if (!d) return null
  return d.toLocaleDateString('en', { day: 'numeric', month: 'short', year: 'numeric' })
}

export function relativeDay(iso: string | null | undefined, now: Date = new Date()): string | null {
  const d = iso ? parseDate(iso) : null
  if (!d) return null
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime()
  const days = Math.round((startOf(now) - startOf(d)) / 86_400_000)
  if (days <= 0) return 'Today'
  if (days === 1) return 'Yesterday'
  if (days < 7) return `${days} days ago`
  return exactDate(iso)
}

export function updatedPhrase(
  iso: string | null | undefined,
  now: Date = new Date(),
): string | null {
  const day = relativeDay(iso, now)
  if (!day) return null
  if (day === 'Today' || day === 'Yesterday') return day.toLowerCase()
  if (day.endsWith('days ago')) return day
  return `on ${day}`
}
