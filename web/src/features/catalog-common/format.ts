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
