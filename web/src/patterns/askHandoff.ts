import { navigateInApp } from '../clientLinks'
import { toast } from './toast'
export const ASK_HANDOFF_KEY = 'agnes.home.ask'
export const ASK_EVENT = 'agnes:ask'

export interface AskEventDetail {
  text: string
}

export function askAgnes(text: string) {
  const event = new CustomEvent<AskEventDetail>(ASK_EVENT, { detail: { text }, cancelable: true })
  if (!window.dispatchEvent(event)) return
  window.location.assign(`/chat?q=${encodeURIComponent(text)}`)
}

export const HANDOFF_DB = 'agnes-handoff'

export type ChatAbout =
  | {
      kind: 'meeting'
      title: string
      start?: string
      end?: string
      all_day?: boolean
      organizer?: string
      location?: string
      attendees?: string[]
      description?: string
      url?: string
      join_url?: string
      brief?: string[]
    }
  | {
      kind: 'issue'
      key?: string
      title: string
      status?: string
      due?: string
      project?: string
      labels?: string[]
      description?: string
      url?: string
      brief?: string[]
    }
  | {
      kind: 'documents'
      title: string
      files: string[]
    }

const DEFAULT_SLOT = 'home'

const newSlot = () => `home-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

function stashFiles(files: File[], slot: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open(HANDOFF_DB, 1)
    open.onupgradeneeded = () => open.result.createObjectStore('files')
    open.onerror = () => reject(open.error)
    open.onsuccess = () => {
      const db = open.result
      const tx = db.transaction('files', 'readwrite')
      tx.objectStore('files').put({ files, at: Date.now() }, slot)
      tx.oncomplete = () => {
        db.close()
        resolve()
      }
      tx.onerror = () => reject(tx.error)
    }
  })
}

function clearFiles(slot: string) {
  try {
    const open = indexedDB.open(HANDOFF_DB, 1)
    open.onupgradeneeded = () => open.result.createObjectStore('files')
    open.onsuccess = () => {
      const db = open.result
      const tx = db.transaction('files', 'readwrite')
      tx.objectStore('files').delete(slot)
      tx.oncomplete = () => db.close()
    }
  } catch {
    return
  }
}

export function askInChat(
  question: string,
  files: File[] = [],
  about?: ChatAbout,
  send = false,
  session: string | null = null,
  draft = false,
): Promise<boolean> {
  const text = question.trim()
  if (!text && files.length === 0) return Promise.resolve(false)
  const slot = newSlot()
  const go = (count: number) => {
    try {
      sessionStorage.setItem(
        ASK_HANDOFF_KEY,
        JSON.stringify({
          text,
          files: count,
          slot,
          at: Date.now(),
          ...(about && text ? { about } : {}),
          ...(send ? { send: true } : {}),
          ...(draft && !send ? { draft: true } : {}),
          ...(session ? { session } : {}),
        }),
      )
      const href = session ? `/chat?session=${encodeURIComponent(session)}` : '/chat'
      if (window.location.pathname === '/chat' || !navigateInApp(href)) window.location.assign(href)
    } catch {
      if (count > 0) clearFiles(slot)
      window.location.assign(`/chat?q=${encodeURIComponent(text)}`)
    }
    return true
  }
  if (files.length === 0) return Promise.resolve(go(0))
  return stashFiles(files, slot).then(
    () => go(files.length),
    () => {
      toast.error('Your browser could not hold the files for the chat. Attach them again there.')
      return text ? go(0) : false
    },
  )
}

export const CHAT_TOOL_KEY = 'agnes.home.tool'

export type ChatTool = 'data' | 'media' | 'artifact' | 'store' | 'existing'

export function openChatTool(tool: ChatTool, draft = '', files: File[] = []) {
  const slot = newSlot()
  const go = () => {
    try {
      sessionStorage.setItem(
        CHAT_TOOL_KEY,
        JSON.stringify({ tool, draft: draft.trim(), files: files.length, slot, at: Date.now() }),
      )
    } catch {
      if (files.length > 0) clearFiles(slot)
      return window.location.assign('/chat')
    }
    window.location.assign('/chat')
  }
  if (files.length === 0) return go()
  void stashFiles(files, slot).then(go, go)
}

export const HANDOFF_MAX_AGE_MS = 60_000

export interface HomeAsk {
  text: string
  files: number
  slot: string
  about: ChatAbout | null
  send: boolean
  session: string | null
  draft?: boolean
}

export interface HomeTool {
  tool: ChatTool
  draft: string
  files: number
  slot: string
}

const CHAT_TOOLS: ReadonlySet<string> = new Set(['data', 'media', 'artifact', 'store', 'existing'])

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isChatAbout = (value: unknown): value is ChatAbout =>
  isRecord(value) &&
  (value.kind === 'meeting' || value.kind === 'issue' || value.kind === 'documents') &&
  typeof value.title === 'string'

const isChatTool = (value: unknown): value is ChatTool =>
  typeof value === 'string' && CHAT_TOOLS.has(value)

const readRecord = (key: string, remove: boolean): Record<string, unknown> | null => {
  try {
    const raw = sessionStorage.getItem(key)
    if (raw === null) return null
    if (remove) sessionStorage.removeItem(key)
    const data: unknown = JSON.parse(raw)
    return isRecord(data) ? data : null
  } catch {
    return null
  }
}

const slotOf = (data: Record<string, unknown>) =>
  typeof data.slot === 'string' && data.slot.startsWith(DEFAULT_SLOT) ? data.slot : DEFAULT_SLOT

const isFresh = (at: unknown, now: number) =>
  typeof at === 'number' && now - at <= HANDOFF_MAX_AGE_MS

const takeRecord = (key: string) => readRecord(key, true)

const homeAsk = (data: Record<string, unknown> | null, now: number): HomeAsk | null => {
  if (!data || typeof data.text !== 'string' || !isFresh(data.at, now)) return null
  const text = data.text.trim()
  const files = typeof data.files === 'number' && Number.isInteger(data.files) ? data.files : 0
  return {
    text,
    files: Math.max(files, 0),
    slot: slotOf(data),
    about: text && isChatAbout(data.about) ? data.about : null,
    send: data.send === true,
    session: typeof data.session === 'string' && data.session ? data.session : null,
    ...(data.draft === true ? { draft: true } : {}),
  }
}

export const takeHomeAsk = (now = Date.now()): HomeAsk | null =>
  homeAsk(takeRecord(ASK_HANDOFF_KEY), now)

export const peekHomeAsk = (now = Date.now()): HomeAsk | null =>
  homeAsk(readRecord(ASK_HANDOFF_KEY, false), now)

export const takeHomeTool = (now = Date.now()): HomeTool | null => {
  const data = takeRecord(CHAT_TOOL_KEY)
  if (!data || !isChatTool(data.tool) || !isFresh(data.at, now)) return null
  return {
    tool: data.tool,
    draft: typeof data.draft === 'string' ? data.draft.trim() : '',
    files:
      typeof data.files === 'number' && Number.isInteger(data.files) ? Math.max(data.files, 0) : 0,
    slot: slotOf(data),
  }
}

export const takeHomeFiles = (now = Date.now(), slot = DEFAULT_SLOT): Promise<File[]> =>
  new Promise((resolve) => {
    try {
      const open = indexedDB.open(HANDOFF_DB, 1)
      open.onupgradeneeded = () => open.result.createObjectStore('files')
      open.onerror = () => resolve([])
      open.onblocked = () => resolve([])
      open.onsuccess = () => {
        try {
          const db = open.result
          const tx = db.transaction('files', 'readwrite')
          const store = tx.objectStore('files')
          const read = store.get(slot)
          read.onsuccess = () => {
            const record: unknown = read.result
            store.delete(slot)
            const files =
              isRecord(record) && Array.isArray(record.files) && isFresh(record.at, now)
                ? record.files.filter((file): file is File => file instanceof File)
                : []
            resolve(files)
            const sweep = store.openCursor()
            sweep.onsuccess = () => {
              const cursor = sweep.result
              if (!cursor) return
              const stored: unknown = cursor.value
              if (!isRecord(stored) || !isFresh(stored.at, now)) cursor.delete()
              cursor.continue()
            }
          }
          read.onerror = () => resolve([])
          tx.oncomplete = () => db.close()
        } catch {
          resolve([])
        }
      }
    } catch {
      resolve([])
    }
  })
