import { describe, expect, it } from 'vitest'
import type { CommentThread } from './api'
import {
  commentHeading,
  commentMeta,
  commentPreview,
  commentStatusText,
  emptyText,
} from './comments'

const thread = (over: Partial<CommentThread>): CommentThread => ({ id: 't1', ...over })

describe('artifact comments', () => {
  it('heads a document with its title or first line, a passage with its quote', () => {
    expect(commentHeading(thread({ kind: 'document', title: 'Round 1' }))).toBe('Round 1')
    expect(commentHeading(thread({ kind: 'document', body: '# Plan\nmore' }))).toBe('Plan')
    expect(commentHeading(thread({ kind: 'passage', selector: { exact: 'grew in Q3' } }))).toBe(
      '“grew in Q3”',
    )
  })

  it('previews three lines and says where it was addressed', () => {
    expect(commentPreview(thread({ body: 'a\n\nb\nc\nd' }))).toBe('a b c')
    expect(commentStatusText(thread({ status: 'addressed', addressed_in_version: 3 }))).toBe(
      'Addressed in v3',
    )
  })

  it('counts replies and names the author', () => {
    expect(
      commentMeta(
        thread({
          author_name: 'Dana',
          version_number: 2,
          replies: [
            { id: 'r', body: 'x' },
            { id: 's', body: 'y' },
          ],
        }),
      ),
    ).toBe('Dana · on v2 · 2 replies')
  })

  it('tells a reader they see only their own comments', () => {
    expect(emptyText('open', 'own')).toBe('No open comments. You see only your own comments.')
  })
})
