import { useEffect, useRef } from 'react'

const KEY = 'agnes.home.shape'

function read(): Record<string, number> {
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(KEY) ?? '{}')
    return saved && typeof saved === 'object' ? (saved as Record<string, number>) : {}
  } catch {
    return {}
  }
}

export function lastShape(section: string): number | undefined {
  const rows = read()[section]
  return typeof rows === 'number' ? rows : undefined
}

export function useRememberShape(section: string, rows: number | undefined) {
  useEffect(() => {
    if (rows === undefined) return
    try {
      window.localStorage.setItem(KEY, JSON.stringify({ ...read(), [section]: rows }))
    } catch {
      return
    }
  }, [section, rows])
}

export function useSettledHeight<T extends HTMLElement>(section: string, settled: boolean) {
  const ref = useRef<T>(null)
  useEffect(() => {
    if (!settled || !ref.current) return
    const height = Math.round(ref.current.getBoundingClientRect().height)
    try {
      window.localStorage.setItem(KEY, JSON.stringify({ ...read(), [`${section}:px`]: height }))
    } catch {
      return
    }
  }, [section, settled])
  const reserved = settled ? undefined : lastShape(`${section}:px`)
  return { ref, style: reserved ? { minHeight: reserved } : undefined }
}
