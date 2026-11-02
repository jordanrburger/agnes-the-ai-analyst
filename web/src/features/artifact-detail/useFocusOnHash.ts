import { useEffect } from 'react'

const FOCUS_DELAY_MS = 350
const ATTEMPTS = 10

export const HASH_FOCUS: Record<string, (root: HTMLElement) => HTMLElement | null> = {
  lifecycle: (root) =>
    root.querySelector<HTMLElement>('input[type="date"]') ??
    root.querySelector<HTMLElement>('input, select, button[role="combobox"]'),
  'pd-tags': (root) =>
    Array.from(root.querySelectorAll<HTMLElement>('button')).find(
      (button) => button.textContent?.trim() === 'Add tag',
    ) ?? null,
}

export function focusHashTarget(hash: string, doc: Document = document): boolean {
  const id = hash.replace(/^#/, '')
  const pick = HASH_FOCUS[id]
  const root = doc.getElementById(id)
  const target = pick && root ? pick(root) : null
  if (!target) return false
  target.focus()
  return true
}

export function useFocusOnHash() {
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined
    const attempt = (left: number) => {
      if (focusHashTarget(window.location.hash) || left <= 0) return
      timer = setTimeout(() => attempt(left - 1), FOCUS_DELAY_MS)
    }
    const start = () => {
      clearTimeout(timer)
      if (HASH_FOCUS[window.location.hash.replace(/^#/, '')])
        timer = setTimeout(() => attempt(ATTEMPTS), FOCUS_DELAY_MS)
    }
    start()
    window.addEventListener('hashchange', start)
    return () => {
      clearTimeout(timer)
      window.removeEventListener('hashchange', start)
    }
  }, [])
}
