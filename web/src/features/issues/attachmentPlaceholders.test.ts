import { describe, expect, it } from 'vitest'
import { placeholderAttachmentId, placeholderLabels } from './attachmentPlaceholders'

describe('placeholderAttachmentId', () => {
  const labels = placeholderLabels({
    removed: [{ id: 'a1', filename: 'old.zip' }, { id: 'bad id' }, {}],
  })

  it('keeps only well-formed ids', () => {
    expect([...labels.keys()]).toEqual(['a1'])
  })

  it('matches the exact path of this report and a listed id', () => {
    expect(placeholderAttachmentId('/api/issues/i1/attachments/a1', 'i1', labels)).toBe('a1')
    expect(placeholderAttachmentId(' /api/issues/i1/attachments/a1 ', 'i1', labels)).toBe('a1')
  })

  it('refuses another report, another id, a longer path and an absolute URL', () => {
    expect(placeholderAttachmentId('/api/issues/i2/attachments/a1', 'i1', labels)).toBeNull()
    expect(placeholderAttachmentId('/api/issues/i1/attachments/a2', 'i1', labels)).toBeNull()
    expect(placeholderAttachmentId('/api/issues/i1/attachments/a1/x', 'i1', labels)).toBeNull()
    expect(
      placeholderAttachmentId('https://example.com/api/issues/i1/attachments/a1', 'i1', labels),
    ).toBeNull()
    expect(placeholderAttachmentId(undefined, 'i1', labels)).toBeNull()
  })
})

describe('placeholderLabels', () => {
  it('says removed over not available over on its way for one id', () => {
    const labels = placeholderLabels({
      pending: [
        { id: 'a1', filename: 'one.png' },
        { id: 'a2', filename: 'two.png' },
        { id: 'a3', filename: 'three.png' },
      ],
      unavailable: [
        { id: 'a1', filename: 'one.png' },
        { id: 'a2', filename: 'two.png' },
      ],
      removed: [{ id: 'a1', filename: 'one.png' }],
    })
    expect(labels.get('a1')).toBe('one.png — Removed by support')
    expect(labels.get('a2')).toBe('two.png — Not available')
    expect(labels.get('a3')).toBe('three.png — On its way')
  })
})
