import type { MemoryRow, WriteMode } from './api'
import { pluralWord } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

export function budgetLine(active: MemoryRow[]): string {
  const chars = active.reduce((sum, row) => sum + row.content.length, 0)
  const noun = pluralWord(active.length, 'note')
  return (
    `${active.length} ${noun} · ${formatNumber(chars)} of 24 000 characters used. ` +
    'When the limit is reached, notes that no longer fit stop being loaded.'
  )
}

export function failureText(error: unknown): string {
  const message = error instanceof Error ? error.message : String(error)
  try {
    const parsed = JSON.parse(message) as { message?: unknown }
    if (typeof parsed.message === 'string') return parsed.message
  } catch {
    return message
  }
  return message
}

export function flagReasons(row: MemoryRow): string[] {
  return row.flags.flatMap((flag) => (typeof flag.reason === 'string' ? [flag.reason] : []))
}

export const writeMode = (raw: string | null | undefined): WriteMode =>
  raw === 'off' || raw === 'propose' ? raw : 'auto'

export function promotionMark(row: MemoryRow): string | null {
  const promotion = row.promotion
  if (!promotion) return null
  if (promotion.status === 'submitted') return 'Under review: suggested for everyone'
  if (promotion.mark === 'shared') return 'Shared with your organization'
  if (promotion.mark === 'led_to_correction')
    return "Led to a correction in your organization's knowledge"
  return null
}

export const underReview = (row: MemoryRow): boolean => row.promotion?.status === 'submitted'

export const alreadyShared = (row: MemoryRow): boolean => row.promotion?.status === 'applied'
