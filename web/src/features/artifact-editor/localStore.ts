import type { Draft } from './api'

export interface LocalRecord {
  baseServerRevision: number
  dirty: boolean
  lastAckHash: string
  content: Draft
  savedAt: number
}

const DB_NAME = 'agnes-artifact-editor'
const STORE = 'copies'

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') {
      reject(new Error('This browser has no local storage for drafts'))
      return
    }
    const request = indexedDB.open(DB_NAME, 1)
    request.onupgradeneeded = () => request.result.createObjectStore(STORE)
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error ?? new Error('Local storage is not available'))
    request.onblocked = () => reject(new Error('Local storage is busy'))
  })
}

async function withStore<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  const db = await open()
  try {
    return await new Promise<T>((resolve, reject) => {
      const request = run(db.transaction(STORE, mode).objectStore(STORE))
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error ?? new Error('Local storage failed'))
    })
  } finally {
    db.close()
  }
}

export const recordKey = (userId: string, workingCopyId: string) => `${userId}:${workingCopyId}`

export async function readLocal(key: string): Promise<LocalRecord | null> {
  const found = await withStore<LocalRecord | undefined>('readonly', (store) => store.get(key))
  return found ?? null
}

export async function writeLocal(key: string, record: LocalRecord): Promise<void> {
  await withStore('readwrite', (store) => store.put(record, key))
}

export async function clearLocal(key: string): Promise<void> {
  await withStore('readwrite', (store) => store.delete(key))
}
