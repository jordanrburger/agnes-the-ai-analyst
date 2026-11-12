const KEY = 'agnes.channels.unreadFrom'
const TTL_MS = 2 * 60 * 1000

interface Entry {
  from: number
  at: number
}

const storage = (): Storage | null => {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

const isEntry = (value: unknown): value is Entry =>
  typeof value === 'object' &&
  value !== null &&
  'from' in value &&
  'at' in value &&
  typeof value.from === 'number' &&
  typeof value.at === 'number'

export const readStore = (store: Pick<Storage, 'getItem'> | null): Record<string, Entry> => {
  if (!store) return {}
  try {
    const parsed: unknown = JSON.parse(store.getItem(KEY) || '{}')
    if (typeof parsed !== 'object' || parsed === null) return {}
    return Object.fromEntries(Object.entries(parsed).filter(([, entry]) => isEntry(entry)))
  } catch {
    return {}
  }
}

export const freshUnreadFrom = (
  threadId: string,
  now = Date.now(),
  store: Pick<Storage, 'getItem'> | null = storage(),
): number | null => {
  const entry = readStore(store)[threadId]
  if (!entry || now - entry.at > TTL_MS) return null
  return entry.from
}

export const rememberUnreadFrom = (
  threadId: string,
  from: number,
  now = Date.now(),
  store: Pick<Storage, 'getItem' | 'setItem'> | null = storage(),
): void => {
  if (!store) return
  try {
    const kept = Object.fromEntries(
      Object.entries(readStore(store)).filter(([, entry]) => now - entry.at <= TTL_MS),
    )
    const existing = kept[threadId]
    if (!existing || existing.from > from) kept[threadId] = { from, at: now }
    store.setItem(KEY, JSON.stringify(kept))
  } catch {
    return
  }
}

export const clearUnreadFrom = (threadId: string): void => {
  const store = storage()
  if (!store) return
  try {
    const entries = readStore(store)
    if (!(threadId in entries)) return
    delete entries[threadId]
    store.setItem(KEY, JSON.stringify(entries))
  } catch {
    return
  }
}

export const initialNewFrom = (readSeq: number, remembered: number | null): number =>
  remembered !== null && remembered < readSeq ? remembered : readSeq
