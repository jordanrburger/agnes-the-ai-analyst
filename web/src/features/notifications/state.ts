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

export type RowStatus = 'handled' | 'blocked' | 'expiring' | null

/** Only failures wear the "Run failed" mark; "asking you" and tool-call rows do not. */
export function isScheduleFailure(item: Pick<NotificationItem, 'body'>): boolean {
  const event = (item.body ?? '').split(' · ')[0]?.trim().toLowerCase() ?? ''
  return !event.startsWith('asking') && !event.startsWith('tool call')
}

export function rowStatus(item: NotificationItem): RowStatus {
  if (isHandled(item)) return 'handled'
  if (item.kind === 'admin_queue' && item.target_type === 'store_submissions') return 'blocked'
  if (item.kind === 'agent_schedule_attention') return isScheduleFailure(item) ? 'blocked' : null
  if (item.kind === 'store_submission' && /\bblocked\b/i.test(`${item.title} ${item.body ?? ''}`))
    return 'blocked'
  if (item.kind === 'artifact_code_review') return 'blocked'
  if (item.kind === 'artifact_expiry') return 'expiring'
  return null
}

export function rowStatusLabel(item: NotificationItem): string | null {
  const status = rowStatus(item)
  if (status === 'handled') return 'Handled'
  if (status === 'expiring') return 'Expires soon'
  if (item.kind === 'artifact_code_review' && status === 'blocked') return 'On hold'
  if (status === 'blocked')
    return item.kind === 'agent_schedule_attention' ? 'Run failed' : 'Blocked'
  return null
}
