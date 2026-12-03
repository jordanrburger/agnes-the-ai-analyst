import { useSyncExternalStore } from 'react'

const QUERY = '(max-width: 640px)'

function subscribe(onChange: () => void) {
  const list = window.matchMedia?.(QUERY)
  list?.addEventListener('change', onChange)
  return () => list?.removeEventListener('change', onChange)
}

function snapshot() {
  return window.matchMedia?.(QUERY).matches ?? false
}

export function useNarrowHeader(): boolean {
  return useSyncExternalStore(subscribe, snapshot, () => false)
}
