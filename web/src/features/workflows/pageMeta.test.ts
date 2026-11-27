import { describe, expect, it } from 'vitest'
import { subtitleOf } from './pageMeta'
import type { Definition } from './types'

describe('subtitleOf', () => {
  it('keeps the first paragraph as one plain line', () => {
    const definition = {
      description: '**Weekly** report.\nSecond line.\n\nSecond paragraph.',
    } as unknown as Definition
    expect(subtitleOf(definition, 'Other').line).toBe('Weekly report. Second line.')
  })

  it('cuts a long line and keeps the whole text for the tooltip', () => {
    const long = 'word '.repeat(80).trim()
    const result = subtitleOf({ description: long } as unknown as Definition, 'Other')
    expect(result.line.endsWith('…')).toBe(true)
    expect(result.line.length).toBeLessThanOrEqual(141)
    expect(result.full).toBe(long)
  })
})
