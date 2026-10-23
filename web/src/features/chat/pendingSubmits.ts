import { z } from 'zod'
import type { HistoryMessage } from './model'

const PendingSchema = z.array(
  z.object({
    id: z.string(),
    text: z.string(),
    afterMessageId: z.string().nullable(),
    unsent: z.boolean(),
  }),
)

export type PendingSubmit = z.infer<typeof PendingSchema>[number]

const key = (chatId: string) => `agnes-chat-pending:${chatId}`

export const readPending = (chatId: string): PendingSubmit[] => {
  try {
    const raw = sessionStorage.getItem(key(chatId))
    if (!raw) return []
    const parsed = PendingSchema.safeParse(JSON.parse(raw))
    return parsed.success ? parsed.data : []
  } catch {
    return []
  }
}

export const writePending = (chatId: string, submits: readonly PendingSubmit[]) => {
  try {
    if (submits.length > 0) sessionStorage.setItem(key(chatId), JSON.stringify(submits))
    else sessionStorage.removeItem(key(chatId))
  } catch {
    return
  }
}

export const updatePending = (
  chatId: string,
  change: (submits: PendingSubmit[]) => PendingSubmit[],
) => writePending(chatId, change(readPending(chatId)))

export const settleAgainstRows = (
  submits: readonly PendingSubmit[],
  rows: readonly HistoryMessage[],
  viewerEmail: string | undefined,
): PendingSubmit[] => {
  const mine = rows.filter(
    (r) => r.role === 'user' && (!r.sender_email || r.sender_email === viewerEmail),
  )
  const byId = new Set(mine.flatMap((r) => (r.client_msg_id ? [r.client_msg_id] : [])))
  const loose = mine.filter((r) => !r.client_msg_id).map((r) => r.content ?? '')
  return submits.filter((submit) => {
    if (byId.has(submit.id)) return false
    const at = loose.indexOf(submit.text)
    if (at === -1) return true
    loose.splice(at, 1)
    return false
  })
}
