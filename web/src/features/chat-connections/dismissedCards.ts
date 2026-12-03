const STORAGE_KEY = 'agnes:dismissed-connection-cards'

const MAX_ENTRIES = 200

const entryKey = (sessionId: string, ref: string, kind: string) => `${sessionId}|${ref}|${kind}`

const store = (): Storage | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

const readAll = (): string[] => {
  try {
    const parsed: unknown = JSON.parse(store()?.getItem(STORAGE_KEY) ?? '[]')
    return Array.isArray(parsed)
      ? parsed.filter((item): item is string => typeof item === 'string')
      : []
  } catch {
    return []
  }
}

export const isCardDismissed = (sessionId: string, ref: string, kind: string): boolean =>
  readAll().includes(entryKey(sessionId, ref, kind))

export const rememberCardDismissed = (sessionId: string, ref: string, kind: string) => {
  const key = entryKey(sessionId, ref, kind)
  const next = [...readAll().filter((item) => item !== key), key].slice(-MAX_ENTRIES)
  try {
    store()?.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    return
  }
}
