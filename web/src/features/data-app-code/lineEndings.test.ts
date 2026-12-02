import { describe, expect, it } from 'vitest'
import { forSave, toLf, usesCrlf } from './lineEndings'

describe('lineEndings', () => {
  it('turns a CRLF file into an LF buffer and back on save, keeping the final newline as it was', () => {
    for (const loaded of ['a\r\nb\r\n', 'a\r\nb']) {
      expect(usesCrlf(loaded)).toBe(true)
      const buffer = toLf(loaded)
      expect(buffer).not.toContain('\r')
      expect(forSave(buffer, true)).toBe(loaded)
    }
  })

  it('leaves an LF file and a mixed file untouched', () => {
    expect(usesCrlf('a\nb\n')).toBe(false)
    expect(usesCrlf('a\r\nb\n')).toBe(false)
    expect(forSave('a\nb', false)).toBe('a\nb')
  })
})
