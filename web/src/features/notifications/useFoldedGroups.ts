import { useCallback, useState } from 'react'

export const FOLDED_STORAGE_KEY = 'agnes.inbox.folded'

function readFolded(): ReadonlySet<string> {
  try {
    const raw = window.localStorage.getItem(FOLDED_STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : []
    return new Set(Array.isArray(parsed) ? parsed.filter((key) => typeof key === 'string') : [])
  } catch {
    return new Set()
  }
}

export function useFoldedGroups(): [ReadonlySet<string>, (key: string) => void] {
  const [folded, setFolded] = useState(readFolded)
  const toggle = useCallback((key: string) => {
    setFolded((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      try {
        window.localStorage.setItem(FOLDED_STORAGE_KEY, JSON.stringify([...next]))
      } catch {
        return next
      }
      return next
    })
  }, [])
  return [folded, toggle]
}
