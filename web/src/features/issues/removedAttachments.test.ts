import { describe, expect, it } from 'vitest'
import { removedAttachmentId, removedFilenames } from './removedAttachments'

describe('removedAttachmentId', () => {
  const names = removedFilenames([{ id: 'a1', filename: 'old.zip' }, { id: 'bad id' }, {}])

  it('keeps only well-formed ids', () => {
    expect([...names.keys()]).toEqual(['a1'])
  })

  it('matches the exact path of this report and a removed id', () => {
    expect(removedAttachmentId('/api/issues/i1/attachments/a1', 'i1', names)).toBe('a1')
    expect(removedAttachmentId(' /api/issues/i1/attachments/a1 ', 'i1', names)).toBe('a1')
  })

  it('refuses another report, another id, a longer path and an absolute URL', () => {
    expect(removedAttachmentId('/api/issues/i2/attachments/a1', 'i1', names)).toBeNull()
    expect(removedAttachmentId('/api/issues/i1/attachments/a2', 'i1', names)).toBeNull()
    expect(removedAttachmentId('/api/issues/i1/attachments/a1/x', 'i1', names)).toBeNull()
    expect(
      removedAttachmentId('https://example.com/api/issues/i1/attachments/a1', 'i1', names),
    ).toBeNull()
    expect(removedAttachmentId(undefined, 'i1', names)).toBeNull()
  })
})
