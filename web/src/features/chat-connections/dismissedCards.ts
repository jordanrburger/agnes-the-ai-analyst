const STORAGE_KEY = 'agnes:dismissed-connection-offers'

const MAX_ENTRIES = 200

const offerKey = (sessionId: string, offerId: string) => `${sessionId}|${offerId}`

const store = (): Storage | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

const readAll = (): Record<string, string> => {
  try {
    const parsed: unknown = JSON.parse(store()?.getItem(STORAGE_KEY) ?? '{}')
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(
        (entry): entry is [string, string] => typeof entry[1] === 'string',
      ),
    )
  } catch {
    return {}
  }
}

const writeAll = (entries: Record<string, string>) => {
  try {
    store()?.setItem(STORAGE_KEY, JSON.stringify(entries))
  } catch {
    return
  }
}

export const dismissedKindOf = (sessionId: string, offerId: string): string | null =>
  readAll()[offerKey(sessionId, offerId)] ?? null

export const rememberCardDismissed = (sessionId: string, offerId: string, kind: string) => {
  const key = offerKey(sessionId, offerId)
  const others = Object.entries(readAll()).filter(([other]) => other !== key)
  writeAll(Object.fromEntries([...others, [key, kind]].slice(-MAX_ENTRIES)))
}

export const forgetCardDismissed = (sessionId: string, offerId: string) => {
  const key = offerKey(sessionId, offerId)
  const entries = readAll()
  if (!(key in entries)) return
  writeAll(Object.fromEntries(Object.entries(entries).filter(([other]) => other !== key)))
}
