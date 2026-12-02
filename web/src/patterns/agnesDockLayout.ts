import { useCallback, useLayoutEffect, useMemo, useRef, useState } from 'react'

// One layout model for every docked Agnes conversation (the Ask under an app,
// the workflow designer). Bottom and right push the page aside, so what the
// person asked about stays visible; float sits over it as a window they move.
// Right is only offered while the host keeps its own minimum width, so an app
// is never squeezed until it clips.

export type DockPlacement = 'bottom' | 'right' | 'float'

export interface FloatBox {
  right: number
  bottom: number
  width: number
  height: number
}

export interface DockLayout {
  placement: DockPlacement
  width: number | null
  float: FloatBox | null
}

export interface DockSurface {
  key: string
  defaultPlacement: DockPlacement
  hostMinWidth: number
  legacyPlacement?: () => DockPlacement | null
}

export interface FittedDock {
  placement: DockPlacement
  chosen: DockPlacement
  canDockRight: boolean
  width: number
  maxWidth: number
}

export const DOCK_MIN_WIDTH = 380
export const DOCK_MAX_WIDTH = 720
export const DOCK_DEFAULT_WIDTH = 420
export const DOCK_GAP = 16
export const FLOAT_EDGE = 12
export const FLOAT_MIN = { width: 360, height: 360 }
export const FLOAT_DEFAULT: FloatBox = { right: 16, bottom: 16, width: 420, height: 520 }

const STORAGE_PREFIX = 'agnes.dock.'
const PLACEMENTS: readonly DockPlacement[] = ['bottom', 'right', 'float']

export function canDockRight(room: number, hostMinWidth: number): boolean {
  return room - hostMinWidth - DOCK_GAP >= DOCK_MIN_WIDTH
}

export function maxDockWidth(room: number, hostMinWidth: number): number {
  return Math.max(DOCK_MIN_WIDTH, Math.min(DOCK_MAX_WIDTH, room - hostMinWidth - DOCK_GAP))
}

export function clampDockWidth(value: number, room: number, hostMinWidth: number): number {
  return Math.round(Math.min(Math.max(value, DOCK_MIN_WIDTH), maxDockWidth(room, hostMinWidth)))
}

export function fitDock(layout: DockLayout, room: number | null, hostMinWidth: number): FittedDock {
  const right = room !== null && canDockRight(room, hostMinWidth)
  const maxWidth = room === null ? DOCK_MIN_WIDTH : maxDockWidth(room, hostMinWidth)
  return {
    placement: layout.placement === 'right' && !right ? 'bottom' : layout.placement,
    chosen: layout.placement,
    canDockRight: right,
    width:
      room === null
        ? DOCK_MIN_WIDTH
        : clampDockWidth(layout.width ?? DOCK_DEFAULT_WIDTH, room, hostMinWidth),
    maxWidth,
  }
}

export function clampFloat(box: FloatBox, area: { width: number; height: number }): FloatBox {
  const roomWidth = Math.max(0, area.width - FLOAT_EDGE * 2)
  const roomHeight = Math.max(0, area.height - FLOAT_EDGE * 2)
  const width = Math.round(Math.min(roomWidth, Math.max(FLOAT_MIN.width, box.width)))
  const height = Math.round(Math.min(roomHeight, Math.max(FLOAT_MIN.height, box.height)))
  return {
    width,
    height,
    right: Math.round(
      Math.min(
        Math.max(FLOAT_EDGE, area.width - width - FLOAT_EDGE),
        Math.max(FLOAT_EDGE, box.right),
      ),
    ),
    bottom: Math.round(
      Math.min(
        Math.max(FLOAT_EDGE, area.height - height - FLOAT_EDGE),
        Math.max(FLOAT_EDGE, box.bottom),
      ),
    ),
  }
}

function positive(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.round(value) : null
}

function floatOf(value: unknown): FloatBox | null {
  if (typeof value !== 'object' || value === null) return null
  const box = value as Record<string, unknown>
  const width = positive(box.width)
  const height = positive(box.height)
  const right = typeof box.right === 'number' && Number.isFinite(box.right) ? box.right : null
  const bottom = typeof box.bottom === 'number' && Number.isFinite(box.bottom) ? box.bottom : null
  return width && height && right !== null && bottom !== null
    ? { width, height, right, bottom }
    : null
}

export function parseDockLayout(raw: string | null, fallback: DockPlacement): DockLayout {
  const empty: DockLayout = { placement: fallback, width: null, float: null }
  if (!raw) return empty
  try {
    const value: unknown = JSON.parse(raw)
    if (typeof value !== 'object' || value === null) return empty
    const record = value as Record<string, unknown>
    return {
      placement: PLACEMENTS.includes(record.placement as DockPlacement)
        ? (record.placement as DockPlacement)
        : fallback,
      width: positive(record.width),
      float: floatOf(record.float),
    }
  } catch {
    return empty
  }
}

function readLayout(surface: DockSurface): DockLayout {
  try {
    const stored = window.localStorage.getItem(STORAGE_PREFIX + surface.key)
    if (stored) return parseDockLayout(stored, surface.defaultPlacement)
  } catch {
    return parseDockLayout(null, surface.defaultPlacement)
  }
  const legacy = surface.legacyPlacement?.() ?? null
  return parseDockLayout(null, legacy ?? surface.defaultPlacement)
}

function saveLayout(key: string, layout: DockLayout): void {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + key, JSON.stringify(layout))
  } catch {
    return
  }
}

export function useDockLayout(
  surface: DockSurface,
  room: number | null,
): [FittedDock, DockLayout, (patch: Partial<DockLayout>) => void] {
  const [layout, setLayout] = useState<DockLayout>(() => readLayout(surface))
  const current = useRef(layout)
  const fitted = useMemo(
    () => fitDock(layout, room, surface.hostMinWidth),
    [layout, room, surface.hostMinWidth],
  )
  const key = surface.key
  const update = useCallback(
    (patch: Partial<DockLayout>) => {
      const prev = current.current
      const next = { ...prev, ...patch }
      if (
        next.placement === prev.placement &&
        next.width === prev.width &&
        next.float === prev.float
      )
        return
      current.current = next
      saveLayout(key, next)
      setLayout(next)
    },
    [key],
  )
  return [fitted, layout, update]
}

export function useRoomWidth(): [(element: HTMLElement | null) => void, number | null] {
  const [element, setElement] = useState<HTMLElement | null>(null)
  const [width, setWidth] = useState<number | null>(null)
  // Measured before paint, so a dock saved on the right never flashes at the
  // bottom on load.
  useLayoutEffect(() => {
    if (!element) return
    const measure = () => setWidth(Math.round(element.getBoundingClientRect().width))
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const watch = new ResizeObserver(measure)
    watch.observe(element)
    return () => watch.disconnect()
  }, [element])
  return [setElement, width]
}

export const isMacLike = () =>
  typeof navigator !== 'undefined' &&
  /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent)

export const dockShortcutLabel = () => (isMacLike() ? '⌘J' : 'Ctrl+J')

export function isDockShortcut(event: {
  key: string
  code?: string
  metaKey: boolean
  ctrlKey: boolean
  altKey: boolean
  shiftKey: boolean
  repeat?: boolean
}): boolean {
  const j = event.code ? event.code === 'KeyJ' : event.key === 'j' || event.key === 'J'
  return j && (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && !event.repeat
}
