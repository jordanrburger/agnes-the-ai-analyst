export function formatRows(rows: number | null | undefined): string | null {
  if (!rows) return null
  return rows.toLocaleString('en-US')
}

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
