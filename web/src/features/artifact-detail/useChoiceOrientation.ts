import { useSyncExternalStore } from 'react'

const query = '(min-width: 1200px)'
const subscribe = (notify: () => void) => {
  if (!window.matchMedia) return () => undefined
  const media = window.matchMedia(query)
  media.addEventListener('change', notify)
  return () => media.removeEventListener('change', notify)
}
const snapshot = () => window.matchMedia?.(query).matches ?? false
const serverSnapshot = () => false

export function useChoiceOrientation(): 'horizontal' | 'vertical' {
  return useSyncExternalStore(subscribe, snapshot, serverSnapshot) ? 'horizontal' : 'vertical'
}
