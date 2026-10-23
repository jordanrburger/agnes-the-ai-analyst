import type { UploadRow } from './attachments'

const CONVERSION_LABELS: Readonly<Record<string, string>> = {
  pending: 'Converting to PDF',
  ready: 'Converted to PDF',
  failed: 'PDF conversion failed',
  refused: 'Not converted to PDF',
  unavailable: 'PDF conversion unavailable',
}

const CONVERTIBLE = /\.(docx?|pptx?|potx|odt|odp|rtf)$/i

export const conversionLabel = (status: string | null | undefined) =>
  status ? (CONVERSION_LABELS[status] ?? null) : null

export const isConvertible = (name: string) => CONVERTIBLE.test(name)

export const pickConversion = (rows: readonly UploadRow[], name: string, chatId: string | null) => {
  let best: UploadRow | null = null
  for (const row of rows) {
    if (row.filename !== name || chatId === null) continue
    const visible = row.owner_chat_id === chatId || row.visible_chat_ids.includes(chatId)
    if (!visible) continue
    if (!best || (row.created_at ?? '') > (best.created_at ?? '')) best = row
  }
  return best?.conversion ?? null
}

const FAST_POLLS = 30
const FAST_DELAY_MS = 10_000
const SLOW_DELAY_MS = 60_000

export const pollDelay = (polls: number) => (polls < FAST_POLLS ? FAST_DELAY_MS : SLOW_DELAY_MS)
