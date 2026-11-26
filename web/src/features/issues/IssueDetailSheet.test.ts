import { describe, expect, it } from 'vitest'
import { commentBadgeLabel } from './IssueDetailSheet'
import type { IssueComment } from './types'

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
