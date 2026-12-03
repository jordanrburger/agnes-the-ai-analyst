import type { NotificationItem } from './api'

export function isHandled(item: NotificationItem): boolean {
  return Boolean(item.resolved_at)
}

export function isUnread(item: NotificationItem): boolean {
  return !item.read_at && !isHandled(item)
}

export interface CellState {
  isNew: (item: NotificationItem) => boolean
  needsYouTab: boolean
  phone: boolean
}

export type RowStatus = 'handled' | 'review' | 'blocked' | 'expiring' | 'dismissed' | null

export function rowStatus(item: NotificationItem): RowStatus {
  if (
    isHandled(item) &&
    item.kind === 'agent_flag' &&
    (item.resolution ?? '').startsWith('Dismissed by ')
  )
    return 'dismissed'
  if (isHandled(item)) return 'handled'
  if (item.kind === 'admin_queue' && item.target_type === 'store_submissions') return 'review'
  if (item.kind === 'store_submission' && /\bblocked\b/i.test(`${item.title} ${item.body ?? ''}`))
    return 'blocked'
  if (item.kind === 'artifact_code_review') return 'blocked'
  if (item.kind === 'artifact_expiry') return 'expiring'
  return null
}

export function rowStatusLabel(item: NotificationItem): string | null {
  const status = rowStatus(item)
  if (status === 'handled') return 'Handled'
  if (status === 'dismissed') return 'Dismissed'
  if (status === 'expiring') return 'Expires soon'
  if (status === 'review') return 'Waiting for admin'
  if (item.kind === 'artifact_code_review' && status === 'blocked') return 'On hold'
  if (status === 'blocked') return 'Blocked'
  return null
}
