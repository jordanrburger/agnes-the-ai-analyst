import { formatDateTime, plural } from '../admin-users/format'
import type { AgentStatus, Digest, Wake } from './api'

export function dispositionText(counts: Record<string, number>): string {
  const parts = Object.entries(counts)
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([name, count]) => `${count} ${name}`)
  return parts.length > 0 ? parts.join(', ') : 'no events'
}

export function wakeLabel(wake: Wake): string {
  const when = formatDateTime(wake.created_at)
  return wake.defer_reason
    ? `${when} — ${wake.state} (${wake.defer_reason})`
    : `${when} — ${wake.state}`
}

export function agentState(status: AgentStatus): string {
  if (!status.provisioned) return 'Starts once you follow an artifact'
  if (status.pause_reason === 'budget') return 'Paused: this month’s budget is used'
  if (status.pause_reason) return 'Paused'
  return 'Waking on your events'
}

export function digestLabel(digest: Digest): string {
  const parked = plural(digest.items.length, 'item', 'items')
  const skipped = plural(digest.skipped.length, 'skipped change', 'skipped changes')
  return `${digest.local_date} — ${parked} parked, ${skipped}`
}

export function failureText(error: unknown): string {
  return error instanceof Error && error.message ? error.message : 'Something went wrong.'
}
