import type { components } from '../../api/schema'
import { personLabel } from '../../patterns/personLabel'
import type { IssueQueueRow } from './types'

export function viaSuffix(
  via: components['schemas']['IssueCommentVia'] | null | undefined,
): string {
  return via ? ' via ' + via.name : ''
}

export function reporterName(row: IssueQueueRow): string {
  const who =
    row.external_reporter?.name ||
    personLabel({
      id: row.created_by,
      name:
        row.created_by_name ||
        (row.created_by === 'system:session-analysis' ? 'Session analysis' : undefined),
      email: row.created_by_email,
    })
  return who + viaSuffix(row.via)
}

export function reporterEmail(row: IssueQueueRow): string | undefined {
  return !row.external_reporter?.name && row.created_by_name
    ? (row.created_by_email ?? undefined)
    : undefined
}
