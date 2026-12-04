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
    plain: z.boolean().optional(),
  }),
)

export type PendingSubmit = z.infer<typeof PendingSchema>[number]

export const RESUME_WITHIN_MS = 24 * 60 * 60 * 1000

const PREFIX = 'agnes-chat-pending:'

export const pendingKey = (chatId: string) => `${PREFIX}${chatId}`

export const parsePending = (raw: string | null): PendingSubmit[] => {
  if (!raw) return []
  try {
    const parsed = PendingSchema.safeParse(JSON.parse(raw))
    return parsed.success ? parsed.data : []
  } catch {
    return []
  }
}

const takeLegacy = (chatId: string): string | null => {
  const raw = sessionStorage.getItem(pendingKey(chatId))
  if (raw === null) return null
  localStorage.setItem(pendingKey(chatId), raw)
  sessionStorage.removeItem(pendingKey(chatId))
  return raw
}

export const readPending = (chatId: string): PendingSubmit[] => {
  try {
    return parsePending(localStorage.getItem(pendingKey(chatId)) ?? takeLegacy(chatId))
  } catch {
    return []
  }
}

export const forgetPending = () => {
  for (const store of [localStorage, sessionStorage]) {
    try {
      for (const stored of Object.keys(store))
        if (stored.startsWith(PREFIX)) store.removeItem(stored)
    } catch {
      continue
    }
  }
}

export const writePending = (chatId: string, submits: readonly PendingSubmit[]) => {
  try {
    if (submits.length > 0) localStorage.setItem(pendingKey(chatId), JSON.stringify(submits))
    else localStorage.removeItem(pendingKey(chatId))
  } catch {
    return
  }
}

export const resumable = (submit: PendingSubmit, now: number) =>
  !submit.unsent &&
  submit.plain === true &&
  submit.at !== undefined &&
  now - submit.at < RESUME_WITHIN_MS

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
