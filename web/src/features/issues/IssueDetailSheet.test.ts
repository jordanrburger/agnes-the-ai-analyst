import { describe, expect, it } from 'vitest'
import { commentBadgeLabel } from './IssueDetailSheet'
import type { IssueComment } from './types'
import { commentAuthorName } from './via'

function comment(fields: Partial<IssueComment>): IssueComment {
  return { author_kind: 'admin', automated: false, author_team: null, ...fields } as IssueComment
}

describe('commentBadgeLabel', () => {
  it('marks an automated answer as Automated instead of its author kind', () => {
    expect(commentBadgeLabel(comment({ automated: true }))).toBe('Automated')
    expect(commentBadgeLabel(comment({ automated: true, author_team: 'Data team' }))).toBe(
      'Automated',
    )
    expect(commentBadgeLabel(comment({}))).toBe('Admin')
    expect(commentBadgeLabel(comment({ author_team: 'Data team' }))).toBe('Data team')
  })
})

describe('commentAuthorName', () => {
  it('labels a deleted account without using the saved email or id', () => {
    expect(
      commentAuthorName(
        comment({ author_id: 'u1', author_email: 'dana@example.com', author_deleted: true }),
      ),
    ).toBe('Deleted user')
  })

  it('names automated answers and hides unresolved author ids', () => {
    expect(commentAuthorName(comment({ author_id: 'connector-id', automated: true }))).toBe(
      'Automated answer',
    )
    expect(
      commentAuthorName(
        comment({ author_id: 'connector-id', automated: true, via: { name: 'Helpdesk' } }),
      ),
    ).toBe('Automated answer via Helpdesk')
    expect(commentAuthorName(comment({ author_id: 'u1' }))).toBe('—')
  })
})
