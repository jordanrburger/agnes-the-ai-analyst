import type { NotificationItem } from './api'

export interface RowActions {
  toggleRead: (item: NotificationItem) => void
  openFull: (item: NotificationItem) => void
  copyLink: (item: NotificationItem) => void
  remove: (item: NotificationItem) => void
  swipe: (item: NotificationItem) => void
  canRemove: boolean
}

export interface RowMenuTarget {
  item: NotificationItem
  x: number
  y: number
}

export function itemLink(
  item: Pick<NotificationItem, 'id' | 'url'>,
  origin: string = window.location.origin,
): string {
  if (item.url) {
    try {
      return new URL(item.url, origin).href
    } catch {
      return `${origin}/inbox?item=${encodeURIComponent(item.id)}`
    }
  }
  return `${origin}/inbox?item=${encodeURIComponent(item.id)}`
}

export function isApplePlatform(): boolean {
  return typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform ?? '')
}

export function copyShortcut(): string {
  return isApplePlatform() ? '⌘C' : 'Ctrl+C'
}

export function readToggleLabel(item: Pick<NotificationItem, 'read_at'>): string {
  return item.read_at ? 'Mark as unread' : 'Mark as read'
}

export const LONG_PRESS_MS = 450
export const LONG_PRESS_SLOP = 10
export const SWIPE_EDGE = 24
export const SWIPE_MIN = 40
export const UNDO_MS = 5000
