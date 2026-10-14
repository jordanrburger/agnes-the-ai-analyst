import { useEffect } from 'react'

function hashTarget(hash: string): string {
  try {
    return decodeURIComponent(hash.slice(1))
  } catch {
    return ''
  }
}

export function useScrollToHash(ready: unknown) {
  useEffect(() => {
    if (!ready) return
    const id = hashTarget(window.location.hash)
    if (id) document.getElementById(id)?.scrollIntoView()
  }, [ready])
}
