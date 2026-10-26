import { useEffect, useRef } from 'react'

function hashTarget(hash: string): string {
  try {
    return decodeURIComponent(hash.slice(1))
  } catch {
    return ''
  }
}

export function useScrollToHash(ready: unknown) {
  const handled = useRef<{ ready: unknown; hash: string } | null>(null)
  useEffect(() => {
    if (!ready) return
    const hash = window.location.hash
    if (handled.current?.ready === ready && handled.current.hash === hash) return
    const id = hashTarget(hash)
    if (!id) return
    const target = document.getElementById(id)
    if (!target) return
    target.scrollIntoView()
    handled.current = { ready, hash }
  })
}
