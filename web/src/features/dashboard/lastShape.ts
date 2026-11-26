import { useEffect, useRef, type RefObject } from 'react'
import { HOME_SHAPE_KEY, HOME_SIZES_KEY, widthBucket } from '../../patterns/homeShape'

const KEY = HOME_SIZES_KEY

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

export function rememberShape(section: string, rows: number) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify({ ...read(), [section]: rows }))
  } catch {
    return
  }
}

export function useRememberShape(section: string, rows: number | undefined) {
  useEffect(() => {
    if (rows !== undefined) rememberShape(section, rows)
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

const HOME_KEY = HOME_SHAPE_KEY

export type HomeShape = { kind: 'start'; lead: string[]; steps: string[] } | { kind: 'sections' }

const strings = (value: unknown): string[] | undefined =>
  Array.isArray(value) && value.every((item) => typeof item === 'string') ? value : undefined

export function lastHomeShape(viewer: string | undefined): HomeShape | undefined {
  if (!viewer) return undefined
  try {
    const saved: unknown = JSON.parse(window.localStorage.getItem(HOME_KEY) ?? 'null')
    if (!saved || typeof saved !== 'object') return undefined
    const shape = saved as Record<string, unknown>
    if (shape.user !== viewer) return undefined
    if (shape.kind === 'sections') return { kind: 'sections' }
    const lead = strings(shape.lead)
    const steps = strings(shape.steps)
    if (shape.kind === 'start' && lead && steps) return { kind: 'start', lead, steps }
    return undefined
  } catch {
    return undefined
  }
}

export function useRememberHome(
  shape: HomeShape | undefined,
  lead: RefObject<HTMLElement | null>,
  viewer: string | undefined,
) {
  const saved = shape && viewer ? JSON.stringify({ ...shape, user: viewer }) : undefined
  useEffect(() => {
    if (!saved) return
    let last = ''
    const write = (extra = {}) => {
      const next = JSON.stringify({ ...JSON.parse(saved), ...extra })
      if (next === last) return
      last = next
      try {
        window.localStorage.setItem(HOME_KEY, next)
      } catch {
        return
      }
    }
    const el = lead.current
    if (!el || typeof ResizeObserver === 'undefined') return write()
    const watch = new ResizeObserver(() =>
      write({
        leadPx: Math.round(el.getBoundingClientRect().height),
        leadAt: widthBucket(window.innerWidth),
      }),
    )
    watch.observe(el)
    return () => watch.disconnect()
  }, [saved, lead])
}
