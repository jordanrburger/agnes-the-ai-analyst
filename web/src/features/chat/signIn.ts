import { z } from 'zod'

const REDIRECT_DELAY_MS = 1200
const StashSchema = z.union([z.string(), z.object({ text: z.string().optional() })])

const stashKey = (chatId: string) => `agnes-chat-draft:${chatId}`

export const stashDraftForSignIn = (chatId: string | null, texts: readonly string[]) => {
  if (!chatId) return
  const text = [takeSignInDraft(chatId), ...texts].filter(Boolean).join('\n\n')
  try {
    if (text) sessionStorage.setItem(stashKey(chatId), JSON.stringify({ text, attachments: [] }))
  } catch {
    return
  }
}

export const takeSignInDraft = (chatId: string | null): string => {
  if (!chatId) return ''
  try {
    const raw = sessionStorage.getItem(stashKey(chatId))
    if (raw === null) return ''
    sessionStorage.removeItem(stashKey(chatId))
    const parsed = StashSchema.safeParse(JSON.parse(raw))
    if (!parsed.success) return raw
    return typeof parsed.data === 'string' ? parsed.data : (parsed.data.text ?? '')
  } catch {
    return ''
  }
}

export const redirectToSignIn = () => {
  const { pathname, search, hash } = window.location
  const next = encodeURIComponent(`${pathname}${search}${hash}`)
  setTimeout(() => window.location.assign(`/login?next=${next}`), REDIRECT_DELAY_MS)
}
