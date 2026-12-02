import type { components } from '../../api/schema'
import { personLabel } from '../../patterns/personLabel'
import type { IssueComment, IssueQueueRow } from './types'

function viaSuffix(via: components['schemas']['IssueCommentVia'] | null | undefined): string {
  return via ? ' via ' + via.name : ''
}

function systemName(id: string | null | undefined): string | undefined {
  if (id === 'system:session-analysis') return 'Session analysis'
  if (id?.startsWith('system:')) return 'System'
}

export function reporterName(row: IssueQueueRow): string {
  const who =
    row.external_reporter?.name ||
    personLabel({
      name:
        row.created_by_name ||
        systemName(row.created_by) ||
        (!row.created_by_email && row.source_surface === 'connector'
          ? 'External reporter'
          : undefined),
      email: row.created_by_email,
      deleted: row.created_by_deleted === true,
    })
  return who + viaSuffix(row.via)
}

export function reporterEmail(row: IssueQueueRow): string | undefined {
  return !row.created_by_deleted && !row.external_reporter?.name && row.created_by_name
    ? (row.created_by_email ?? undefined)
    : undefined
}

export function commentAuthorName(comment: IssueComment): string {
  if (comment.automated) {
    const source = comment.author_display_name || comment.via?.name || comment.author_email
    return source ? 'Automated answer via ' + source : 'Automated answer'
  }
  const who = personLabel({
    name:
      comment.author_display_name ||
      systemName(comment.author_id) ||
      (!comment.author_email && comment.via ? 'External commenter' : undefined),
    email: comment.author_email,
    deleted: comment.author_deleted === true,
  })
  return who + viaSuffix(comment.via)
}
