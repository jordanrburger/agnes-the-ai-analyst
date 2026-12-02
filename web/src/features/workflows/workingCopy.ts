import { useEffect, useSyncExternalStore } from 'react'

const changed = new Set<string>()
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export function setWorkingCopyChanged(id: string, on: boolean): void {
  if (changed.has(id) === on) return
  if (on) changed.add(id)
  else changed.delete(id)
  emit()
}

export function useWorkingCopyChanged(id: string): boolean {
  return useSyncExternalStore(
    subscribe,
    () => changed.has(id),
    () => false,
  )
}

export function useReportWorkingCopy(id: string, on: boolean): void {
  useEffect(() => {
    setWorkingCopyChanged(id, on)
    return () => setWorkingCopyChanged(id, false)
  }, [id, on])
}
