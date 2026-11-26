import { useCallback, useSyncExternalStore } from 'react'

export type ViewValue = string | readonly string[] | null

export type ViewValues = Readonly<Record<string, ViewValue>>

interface Entry {
  values: ViewValues
  chatId: string | null
  title: string
  describe: (values: ViewValues) => string
  touchedAt: number
}

const STORAGE_PREFIX = 'agnes.view.'
const EMPTY: ViewValues = Object.freeze({})

const entries = new Map<string, Entry>()
const listeners = new Set<() => void>()
const sentAt = new Map<string, number>()
let clock = 0

const notify = () => listeners.forEach((listener) => listener())

const subscribe = (listener: () => void) => {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

const isValue = (value: unknown): value is ViewValue =>
  value === null ||
  typeof value === 'string' ||
  (Array.isArray(value) && value.every((item) => typeof item === 'string'))

const readStored = (key: string): ViewValues | null => {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + key)
    if (!raw) return null
    const parsed: unknown = JSON.parse(raw)
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) return null
    const body: unknown = 'v' in parsed ? parsed.v : parsed
    if (typeof body !== 'object' || body === null || Array.isArray(body)) return null
    const values: Record<string, ViewValue> = {}
    for (const [name, value] of Object.entries(body)) if (isValue(value)) values[name] = value
    return values
  } catch {
    return null
  }
}

const MAX_STORED = 200

const prune = (storage: Storage) => {
  const stored: { key: string; at: number }[] = []
  for (let i = 0; i < storage.length; i += 1) {
    const name = storage.key(i)
    if (!name?.startsWith(STORAGE_PREFIX)) continue
    let at = 0
    try {
      const parsed: unknown = JSON.parse(storage.getItem(name) ?? '')
      if (
        typeof parsed === 'object' &&
        parsed !== null &&
        't' in parsed &&
        typeof parsed.t === 'number'
      )
        at = parsed.t
    } catch {
      at = 0
    }
    stored.push({ key: name, at })
  }
  if (stored.length <= MAX_STORED) return
  stored
    .sort((a, b) => a.at - b.at)
    .slice(0, stored.length - MAX_STORED)
    .forEach(({ key }) => storage.removeItem(key))
}

const writeStored = (key: string, values: ViewValues) => {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + key, JSON.stringify({ v: values, t: Date.now() }))
    prune(window.localStorage)
  } catch {
    return
  }
}

export interface ViewRegistration {
  chatId: string | null
  title: string
  persist: boolean
  describe: (values: ViewValues) => string
}

export const useViewValues = (key: string, registration: ViewRegistration) => {
  const values = useSyncExternalStore(
    subscribe,
    () => entries.get(key)?.values ?? EMPTY,
    () => EMPTY,
  )
  const known = entries.get(key)
  if (!known) {
    const stored = registration.persist ? readStored(key) : null
    entries.set(key, {
      values: stored ?? EMPTY,
      chatId: registration.chatId,
      title: registration.title,
      describe: registration.describe,
      touchedAt: 0,
    })
  } else {
    known.describe = registration.describe
    known.title = registration.title
  }
  const shown = entries.get(key)?.values ?? values
  const set = useCallback(
    (name: string, value: ViewValue) => {
      const entry = entries.get(key)
      if (!entry) return
      clock += 1
      entry.values = { ...entry.values, [name]: value }
      entry.touchedAt = clock
      if (registration.persist) writeStored(key, entry.values)
      notify()
    },
    [key, registration.persist],
  )
  return { values: shown, set }
}

export const currentValues = (key: string): ViewValues => entries.get(key)?.values ?? EMPTY

export interface PendingView {
  title: string
  state: string
}

const rows = new Map<string, PendingView & { touchedAt: number }>()

export const referToRow = (chatId: string | null, row: PendingView) => {
  if (chatId === null) return
  clock += 1
  rows.set(chatId, { ...row, touchedAt: clock })
  notify()
}

export const pendingViewContext = (chatId: string | null): PendingView | null => {
  if (chatId === null) return null
  const since = sentAt.get(chatId ?? '') ?? 0
  const row = rows.get(chatId)
  if (row && row.touchedAt > since) return { title: row.title, state: row.state }
  let best: Entry | null = null
  for (const entry of entries.values()) {
    if (entry.chatId !== chatId || entry.touchedAt <= since) continue
    if (!best || entry.touchedAt > best.touchedAt) best = entry
  }
  if (!best) return null
  const state = best.describe(best.values).trim()
  return state ? { title: best.title, state } : null
}

export const markViewContextSent = (chatId: string | null) => {
  sentAt.set(chatId ?? '', clock)
  notify()
}

const SEP = '\u0000'

export const usePendingView = (chatId: string | null): PendingView | null => {
  const key = useSyncExternalStore(
    subscribe,
    () => {
      const view = pendingViewContext(chatId)
      return view ? `${view.title}${SEP}${view.state}` : ''
    },
    () => '',
  )
  if (!key) return null
  const [title = '', state = ''] = key.split(SEP)
  return { title, state }
}

export const resetViewStateForTests = () => {
  entries.clear()
  rows.clear()
  sentAt.clear()
  clock = 0
}
