import { z } from 'zod'
import type { HistoryMessage } from './model'

const PendingSchema = z.array(
  z.object({
    id: z.string(),
    text: z.string(),
    afterMessageId: z.string().nullable(),
    unsent: z.boolean(),
    admission: z.boolean().optional(),
    at: z.number().optional(),
  }),
)

export type PendingSubmit = z.infer<typeof PendingSchema>[number]

export const RESUME_WITHIN_MS = 24 * 60 * 60 * 1000

const PREFIX = 'agnes-chat-pending:'

const key = (chatId: string) => `${PREFIX}${chatId}`

const fresh = (submit: PendingSubmit, now: number) =>
  submit.at === undefined || now - submit.at < RESUME_WITHIN_MS

export const readPending = (chatId: string): PendingSubmit[] => {
  try {
    const raw = localStorage.getItem(key(chatId))
    if (!raw) return []
    const parsed = PendingSchema.safeParse(JSON.parse(raw))
    const now = Date.now()
    return parsed.success ? parsed.data.filter((submit) => fresh(submit, now)) : []
  } catch {
    return []
  }
}

export const forgetPending = () => {
  try {
    for (const stored of Object.keys(localStorage))
      if (stored.startsWith(PREFIX)) localStorage.removeItem(stored)
  } catch {
    return
  }
}

export const writePending = (chatId: string, submits: readonly PendingSubmit[]) => {
  try {
    if (submits.length > 0) localStorage.setItem(key(chatId), JSON.stringify(submits))
    else localStorage.removeItem(key(chatId))
  } catch {
    return
  }
}

export const resumable = (submit: PendingSubmit, now: number) =>
  !submit.unsent && submit.at !== undefined && now - submit.at < RESUME_WITHIN_MS

export const updatePending = (
  chatId: string,
  change: (submits: PendingSubmit[]) => PendingSubmit[],
) => writePending(chatId, change(readPending(chatId)))

export const settleAgainstRows = (
  submits: readonly PendingSubmit[],
  rows: readonly HistoryMessage[],
  viewerEmail: string | undefined,
): PendingSubmit[] => {
  const admitted = new Set(submits.filter((submit) => submit.admission).map((submit) => submit.id))
  const mine = rows.filter(
    (r) =>
      r.role === 'user' &&
      (!r.sender_email ||
        r.sender_email === viewerEmail ||
        (!!r.client_msg_id && admitted.has(r.client_msg_id))),
  )
  const byId = new Set(mine.flatMap((r) => (r.client_msg_id ? [r.client_msg_id] : [])))
  const loose = mine.filter((r) => !r.client_msg_id).map((r) => r.content ?? '')
  return submits.filter((submit) => {
    if (byId.has(submit.id)) return false
    if (submit.admission) return true
    const at = loose.indexOf(submit.text)
    if (at === -1) return true
    loose.splice(at, 1)
    return false
  })
}
