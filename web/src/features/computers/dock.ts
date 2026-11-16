import { useSyncExternalStore } from 'react'

const KEY = 'agnes.computer-dock'
const CHANGED = 'agnes:computer-dock'

function read(): string | null {
  try {
    return window.sessionStorage.getItem(KEY)
  } catch {
    return memory
  }
}

let memory: string | null = null

function set(next: string | null) {
  memory = next
  try {
    if (next) window.sessionStorage.setItem(KEY, next)
    else window.sessionStorage.removeItem(KEY)
  } catch {
    void 0
  }
  document.dispatchEvent(new CustomEvent(CHANGED))
}

export const openDock = (computerId: string) => set(computerId)
export const closeDock = () => set(null)

export function useDockedComputer(): string | null {
  return useSyncExternalStore(
    (listener) => {
      document.addEventListener(CHANGED, listener)
      return () => document.removeEventListener(CHANGED, listener)
    },
    read,
    () => null,
  )
}

export function computerPageHref(computerId: string, from: string | null): string {
  const params = new URLSearchParams({ computer: computerId })
  if (from?.startsWith('/') && !from.startsWith('//')) params.set('from', from)
  return `/computers?${params.toString()}`
}

export function currentPath(): string {
  return `${window.location.pathname}${window.location.search}`
}
