import type { components } from '../../api/schema'
import type { IssueQueueRow } from './types'

export function viaSuffix(
  via: components['schemas']['IssueCommentVia'] | null | undefined,
): string {
  return via ? ' via ' + via.name : ''
}

export function reporterName(row: IssueQueueRow): string {
  const who = row.external_reporter?.name || row.created_by_email || row.created_by || '—'
  return who + viaSuffix(row.via)
}
