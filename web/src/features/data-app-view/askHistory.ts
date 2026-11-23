export interface AskChat {
  id: string
  title: string
  agentId?: string | null
}

const MAX_CHATS = 12
const MAX_TITLE = 60

const storageKey = (slug: string) => `agnes.app-ask.${slug}`

export function readAskChats(slug: string): AskChat[] {
  try {
    const raw = window.localStorage.getItem(storageKey(slug))
    const parsed: unknown = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (row): row is AskChat =>
        typeof row === 'object' &&
        row !== null &&
        typeof (row as AskChat).id === 'string' &&
        typeof (row as AskChat).title === 'string',
    )
  } catch {
    return []
  }
}

export function rememberAskChat(
  slug: string,
  chats: AskChat[],
  id: string,
  question: string,
  agentId: string | null = null,
): AskChat[] {
  if (chats.some((chat) => chat.id === id)) return chats
  const title = question.trim().replace(/\s+/g, ' ').slice(0, MAX_TITLE) || 'Question'
  const next = [{ id, title, agentId }, ...chats].slice(0, MAX_CHATS)
  try {
    window.localStorage.setItem(storageKey(slug), JSON.stringify(next))
  } catch {
    return next
  }
  return next
}

export function forgetAskChat(slug: string, chats: AskChat[], id: string): AskChat[] {
  const next = chats.filter((chat) => chat.id !== id)
  try {
    window.localStorage.setItem(storageKey(slug), JSON.stringify(next))
  } catch {
    return next
  }
  return next
}
