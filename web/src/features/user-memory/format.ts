import type { MemoryRow, WriteMode } from './api'

export function budgetLine(active: MemoryRow[]): string {
  const chars = active.reduce((sum, row) => sum + row.content.length, 0)
  const noun = active.length === 1 ? 'note' : 'notes'
  return (
    `${active.length} ${noun} · ${chars.toLocaleString('en')} of 24 000 characters used. ` +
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
