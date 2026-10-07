import type { NotificationItem } from './api'

export function isHandled(item: NotificationItem): boolean {
  return Boolean(item.resolved_at)
}

export function isUnread(item: NotificationItem): boolean {
  return !item.read_at && !isHandled(item)
}

export interface CellState {
  isNew: (item: NotificationItem) => boolean
  hideLabel?: (item: NotificationItem) => boolean
}
