import { useCallback, useState } from 'react'

const storageKey = (page: string) => `agnes.knowledge.folded.${page}`

function read(page: string, fallback: readonly string[]): ReadonlySet<string> {
  try {
    const raw = window.localStorage.getItem(storageKey(page))
    if (raw) {
      const parsed: unknown = JSON.parse(raw)
      if (Array.isArray(parsed)) return new Set(parsed.filter((k) => typeof k === 'string'))
    }
  } catch {
    return new Set(fallback)
  }
  return new Set(fallback)
}

export function useFolded(
  page: string,
  foldedByDefault: readonly string[],
): [ReadonlySet<string>, (next: ReadonlySet<string>) => void] {
  const [folded, setFolded] = useState(() => read(page, foldedByDefault))
  const update = useCallback(
    (next: ReadonlySet<string>) => {
      setFolded(next)
      try {
        window.localStorage.setItem(storageKey(page), JSON.stringify([...next]))
      } catch {
        return
      }
    },
    [page],
  )
  return [folded, update]
}
