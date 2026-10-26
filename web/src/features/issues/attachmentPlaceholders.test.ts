import { describe, expect, it } from 'vitest'
import { placeholderLabel, placeholderLabels } from './attachmentPlaceholders'

describe('placeholderLabel', () => {
  const labels = placeholderLabels({
    removed: [{ id: 'a1', filename: 'old.zip' }, { id: 'bad id' }, {}],
  })

  it('keeps only well-formed ids', () => {
    expect([...labels.keys()]).toEqual(['a1'])
  })

  it('matches the exact path of this report and a listed id', () => {
    expect(placeholderLabel('/api/issues/i1/attachments/a1', 'i1', labels)).toBe(labels.get('a1'))
    expect(placeholderLabel(' /api/issues/i1/attachments/a1 ', 'i1', labels)).toBe(labels.get('a1'))
  })

  it('refuses another report, another id, a longer path and an absolute URL', () => {
    expect(placeholderLabel('/api/issues/i2/attachments/a1', 'i1', labels)).toBeNull()
    expect(placeholderLabel('/api/issues/i1/attachments/a2', 'i1', labels)).toBeNull()
    expect(placeholderLabel('/api/issues/i1/attachments/a1/x', 'i1', labels)).toBeNull()
    expect(
      placeholderLabel('https://example.com/api/issues/i1/attachments/a1', 'i1', labels),
    ).toBeNull()
    expect(placeholderLabel(undefined, 'i1', labels)).toBeNull()
  })
})
