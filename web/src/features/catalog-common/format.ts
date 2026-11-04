import { formatNumber } from '../../patterns/numberFormat'
import { formatBytes as bytesText } from '../../patterns/numberFormat'
export function formatBytes(bytes: number | null | undefined): string | null {
  return bytes == null || bytes <= 0 ? null : bytesText(bytes)
}

export function formatRows(rows: number | null | undefined): string | null {
  if (rows === null || rows === undefined) return null
  return formatNumber(rows)
}
