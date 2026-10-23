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

function stashFiles(files: File[]): Promise<void> {
  return new Promise((resolve, reject) => {
    const open = indexedDB.open(HANDOFF_DB, 1)
    open.onupgradeneeded = () => open.result.createObjectStore('files')
    open.onerror = () => reject(open.error)
    open.onsuccess = () => {
      const db = open.result
      const tx = db.transaction('files', 'readwrite')
      tx.objectStore('files').put({ files, at: Date.now() }, 'home')
      tx.oncomplete = () => {
        db.close()
        resolve()
      }
      tx.onerror = () => reject(tx.error)
    }
  })
}

function clearFiles() {
  try {
    const open = indexedDB.open(HANDOFF_DB, 1)
    open.onupgradeneeded = () => open.result.createObjectStore('files')
    open.onsuccess = () => {
      const db = open.result
      const tx = db.transaction('files', 'readwrite')
      tx.objectStore('files').delete('home')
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
): Promise<boolean> {
  const text = question.trim()
  if (!text && files.length === 0) return Promise.resolve(false)
  const go = (count: number) => {
    try {
      sessionStorage.setItem(
        ASK_HANDOFF_KEY,
        JSON.stringify({ text, files: count, at: Date.now(), ...(about && text ? { about } : {}) }),
      )
      window.location.assign('/chat')
    } catch {
      if (count > 0) clearFiles()
      window.location.assign(`/chat?q=${encodeURIComponent(text)}`)
    }
    return true
  }
  if (files.length === 0) return Promise.resolve(go(0))
  return stashFiles(files).then(
    () => go(files.length),
    () => {
      toast.error('Your browser could not hold the files for the chat. Attach them again there.')
      return text ? go(0) : false
    },
  )
}

export const CHAT_TOOL_KEY = 'agnes.home.tool'

export type ChatTool = 'data' | 'media' | 'artifact' | 'store' | 'existing'

export function openChatTool(tool: ChatTool, draft = '') {
  try {
    sessionStorage.setItem(
      CHAT_TOOL_KEY,
      JSON.stringify({ tool, draft: draft.trim(), at: Date.now() }),
    )
  } catch {
    return window.location.assign('/chat')
  }
  window.location.assign('/chat')
}
