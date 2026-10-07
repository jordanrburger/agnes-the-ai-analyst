import { describe, expect, it } from 'vitest'
import { markRemovedAttachments, REMOVED_NOTE } from './removedAttachments'

const REMOVED = [{ id: 'a1', filename: 'old *draft*.zip' }]

describe('markRemovedAttachments', () => {
  it('leaves a body alone when nothing was removed', () => {
    expect(markRemovedAttachments('[x](/api/issues/i1/attachments/a1)', [])).toBe(
      '[x](/api/issues/i1/attachments/a1)',
    )
  })

  it('swaps a link and an image for the placeholder with the escaped file name', () => {
    const out = markRemovedAttachments(
      'a [x](/api/issues/i1/attachments/a1) b ![y](/api/issues/i1/attachments/a1 "t") c',
      REMOVED,
    )
    const note = '*old \\*draft\\*.zip — ' + REMOVED_NOTE + '*'
    expect(out).toBe('a ' + note + ' b ' + note + ' c')
  })

  it('swaps a bare minted URL and keeps others', () => {
    expect(
      markRemovedAttachments(
        'x /api/issues/i1/attachments/a1 y /api/issues/i1/attachments/a2',
        REMOVED,
      ),
    ).toBe('x *old \\*draft\\*.zip — ' + REMOVED_NOTE + '* y /api/issues/i1/attachments/a2')
  })

  it('falls back to a generic name', () => {
    expect(markRemovedAttachments('[x](/api/issues/i1/attachments/a1)', [{ id: 'a1' }])).toBe(
      '*attachment — ' + REMOVED_NOTE + '*',
    )
  })
})
