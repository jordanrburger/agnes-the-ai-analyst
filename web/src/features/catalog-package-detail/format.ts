export function formatBytes(bytes: number | null | undefined): string | null {
  if (bytes === null || bytes === undefined || bytes <= 0) return null
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  let n = bytes
  for (const unit of units) {
    if (n < 1024) return unit === 'B' ? `${Math.trunc(n)} ${unit}` : `${n.toFixed(1)} ${unit}`
    n /= 1024
  }
  return `${n.toFixed(1)} PiB`
}

export function dateOnly(iso: string | null | undefined): string | null {
  return iso ? iso.slice(0, 10) : null
}

export function latestSync(tables: { last_sync?: string | null }[]): string | null {
  const dates = tables.map((t) => dateOnly(t.last_sync)).filter((d): d is string => d !== null)
  if (dates.length === 0) return null
  return dates.reduce((max, d) => (d > max ? d : max))
}

export function queryModes(tables: { query_mode: string }[]): string[] {
  const modes = new Set(tables.map((t) => t.query_mode).filter(Boolean))
  return [...modes].sort()
}
