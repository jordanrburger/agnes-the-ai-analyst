import { describe, expect, it } from 'vitest'
import { isReadableText, splitReadable } from './readableText'

describe('readable text detection', () => {
  it('picks multi-line and long strings and leaves short values', () => {
    expect(isReadableText('**Weekly**\n\n- one')).toBe(true)
    expect(isReadableText('x'.repeat(300))).toBe(true)
    expect(isReadableText('project')).toBe(false)
    expect(isReadableText('   ')).toBe(false)
    expect(isReadableText(4)).toBe(false)
  })

  it('splits arguments into readable texts and the rest', () => {
    const { rest, texts } = splitReadable({ body: 'a\nb', type: 'project', n: 2 })
    expect(texts).toEqual([['body', 'a\nb']])
    expect(rest).toEqual({ type: 'project', n: 2 })
  })
})
