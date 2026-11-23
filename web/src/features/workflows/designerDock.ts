import { useCallback, useState } from 'react'

export type DockPlacement = 'bottom' | 'right'

export interface DockLayout {
  placement: DockPlacement
  height: number | null
  width: number | null
}

export const DOCK_STORAGE_KEY = 'agnes.workflows.designer-dock'
export const DOCK_MIN_HEIGHT = 240
export const DOCK_MIN_WIDTH = 320
export const DOCK_MAX_WIDTH = 720
export const DOCK_DEFAULT_WIDTH = 400
export const DOCK_STEP = 16
export const DOCK_BIG_STEP = 64

const DEFAULT_LAYOUT: DockLayout = { placement: 'bottom', height: null, width: null }

export function maxHeight(viewport: number): number {
  return Math.max(DOCK_MIN_HEIGHT, viewport - 120)
}

export function maxWidth(viewport: number): number {
  return Math.max(DOCK_MIN_WIDTH, Math.min(DOCK_MAX_WIDTH, Math.round(viewport * 0.6)))
}

export function clampHeight(value: number, viewport: number): number {
  return Math.round(Math.min(Math.max(value, DOCK_MIN_HEIGHT), maxHeight(viewport)))
}

export function clampWidth(value: number, viewport: number): number {
  return Math.round(Math.min(Math.max(value, DOCK_MIN_WIDTH), maxWidth(viewport)))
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

export function useDesignerDock(): [DockLayout, (patch: Partial<DockLayout>) => void] {
  const [layout, setLayout] = useState<DockLayout>(readDock)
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
  return [layout, update]
}
