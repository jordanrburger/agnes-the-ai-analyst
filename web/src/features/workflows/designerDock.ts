import { useCallback, useMemo, useState, useSyncExternalStore } from 'react'

export type DockPlacement = 'bottom' | 'right'

export interface DockLayout {
  placement: DockPlacement
  height: number | null
  width: number | null
}

export interface FittedDock extends DockLayout {
  canDockRight: boolean
  maxHeight: number
  maxWidth: number
}

export const DOCK_STORAGE_KEY = 'agnes.workflows.designer-dock'
export const DOCK_VIEW_STORAGE_PREFIX = 'agnes.workflows.designer-view.'
export const DOCK_MIN_HEIGHT = 240
export const DOCK_MIN_WIDTH = 320
export const DOCK_MAX_WIDTH = 720
export const DOCK_DEFAULT_WIDTH = 400
export const DOCK_STEP = 16
export const DOCK_BIG_STEP = 64
export const DIAGRAM_MIN_WIDTH = 480
export const DOCK_GAP = 16

const DEFAULT_LAYOUT: DockLayout = { placement: 'bottom', height: null, width: null }

export function maxHeight(viewport: number): number {
  return Math.max(DOCK_MIN_HEIGHT, viewport - 120)
}

export function maxWidth(room: number): number {
  return Math.max(DOCK_MIN_WIDTH, Math.min(DOCK_MAX_WIDTH, room - DIAGRAM_MIN_WIDTH - DOCK_GAP))
}

export function canDockRight(room: number): boolean {
  return room - DIAGRAM_MIN_WIDTH - DOCK_GAP >= DOCK_MIN_WIDTH
}

export function clampHeight(value: number, viewport: number): number {
  return Math.round(Math.min(Math.max(value, DOCK_MIN_HEIGHT), maxHeight(viewport)))
}

export function clampWidth(value: number, room: number): number {
  return Math.round(Math.min(Math.max(value, DOCK_MIN_WIDTH), maxWidth(room)))
}

export function fitDock(
  layout: DockLayout,
  room: number | null,
  viewportHeight: number,
): FittedDock {
  const right = room !== null && canDockRight(room)
  return {
    placement: layout.placement === 'right' && right ? 'right' : 'bottom',
    height: layout.height === null ? null : clampHeight(layout.height, viewportHeight),
    width: room === null ? DOCK_MIN_WIDTH : clampWidth(layout.width ?? DOCK_DEFAULT_WIDTH, room),
    canDockRight: right,
    maxHeight: maxHeight(viewportHeight),
    maxWidth: room === null ? DOCK_MIN_WIDTH : maxWidth(room),
  }
}

function size(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.round(value) : null
}

export function parseDock(raw: string | null): DockLayout {
  if (!raw) return DEFAULT_LAYOUT
  try {
    const value: unknown = JSON.parse(raw)
    if (typeof value !== 'object' || value === null) return DEFAULT_LAYOUT
    const record = value as Record<string, unknown>
    return {
      placement: record.placement === 'right' ? 'right' : 'bottom',
      height: size(record.height),
      width: size(record.width),
    }
  } catch {
    return DEFAULT_LAYOUT
  }
}

function readDock(): DockLayout {
  try {
    return parseDock(window.localStorage.getItem(DOCK_STORAGE_KEY))
  } catch {
    return DEFAULT_LAYOUT
  }
}

function saveDock(layout: DockLayout) {
  try {
    window.localStorage.setItem(DOCK_STORAGE_KEY, JSON.stringify(layout))
  } catch {
    return
  }
}

export type OpenView = 'open' | 'minimized'

export function readDesignerView(artifactId: string): OpenView | null {
  try {
    const value = window.sessionStorage.getItem(DOCK_VIEW_STORAGE_PREFIX + artifactId)
    return value === 'open' || value === 'minimized' ? value : null
  } catch {
    return null
  }
}

export function saveDesignerView(artifactId: string, view: OpenView | 'closed'): void {
  try {
    const key = DOCK_VIEW_STORAGE_PREFIX + artifactId
    if (view === 'closed') window.sessionStorage.removeItem(key)
    else window.sessionStorage.setItem(key, view)
  } catch {
    return
  }
}

function onResize(callback: () => void) {
  window.addEventListener('resize', callback)
  return () => window.removeEventListener('resize', callback)
}

const viewportHeight = () => window.innerHeight

export function useRoomWidth(): [(element: HTMLElement | null) => () => void, number | null] {
  const [width, setWidth] = useState<number | null>(null)
  const ref = useCallback((element: HTMLElement | null) => {
    if (!element) return () => undefined
    const measure = () => setWidth(Math.round(element.getBoundingClientRect().width))
    measure()
    const watch = new ResizeObserver(measure)
    watch.observe(element)
    return () => watch.disconnect()
  }, [])
  return [ref, width]
}

export function useDesignerDock(
  room: number | null,
): [FittedDock, (patch: Partial<DockLayout>) => void] {
  const [layout, setLayout] = useState<DockLayout>(readDock)
  const height = useSyncExternalStore(onResize, viewportHeight)
  const fitted = useMemo(() => fitDock(layout, room, height), [layout, room, height])
  const update = useCallback((patch: Partial<DockLayout>) => {
    setLayout((prev) => {
      const next = { ...prev, ...patch }
      if (
        next.placement === prev.placement &&
        next.height === prev.height &&
        next.width === prev.width
      )
        return prev
      saveDock(next)
      return next
    })
  }, [])
  return [fitted, update]
}
