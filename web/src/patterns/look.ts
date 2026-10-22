import { useSyncExternalStore } from 'react'

const read = () =>
  typeof document !== 'undefined' && document.documentElement.dataset.look === 'next'

function subscribe(notify: () => void) {
  if (typeof MutationObserver === 'undefined' || typeof document === 'undefined') return () => {}
  const observer = new MutationObserver(notify)
  observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-look'] })
  return () => observer.disconnect()
}

export function useLookNext(): boolean {
  return useSyncExternalStore(subscribe, read, () => false)
}
