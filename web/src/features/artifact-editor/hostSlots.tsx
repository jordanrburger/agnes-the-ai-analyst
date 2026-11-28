import { useSyncExternalStore, type ReactNode } from 'react'

export interface SlotStore {
  set: (node: ReactNode) => void
  get: () => ReactNode
  subscribe: (listener: () => void) => () => void
}

export function slotStore(): SlotStore {
  let current: ReactNode = null
  const listeners = new Set<() => void>()
  return {
    set: (node) => {
      current = node
      for (const listener of Array.from(listeners)) listener()
    },
    get: () => current,
    subscribe: (listener) => {
      listeners.add(listener)
      return () => {
        listeners.delete(listener)
      }
    },
  }
}

export function SlotView({ store }: { store: SlotStore }): ReactNode {
  return useSyncExternalStore(store.subscribe, store.get)
}
