import { describe, expect, it } from 'vitest'
import { describeSelection, quoteOf } from './contextSelection'

describe('describeSelection', () => {
  it('labels a plain text selection and keeps its words', () => {
    expect(describeSelection({ exact: 'Revenue grew', prefix: '', suffix: '' })).toEqual({
      label: 'Selected',
      excerpt: 'Revenue grew',
      images: [],
    })
  })

  it('describes a picked chart image with its query and section', () => {
    const chip = describeSelection({
      kind: 'pick',
      text: '',
      query: 'revenue',
      keys: [],
      chart: { kind: 'svg' },
      section: 'Overview',
      image: 'data:image/png;base64,AAA',
    })
    expect(chip.label).toBe('Picked')
    expect(chip.excerpt).toBe(
      'chart image · query: revenue · under “Overview” · chart image attached',
    )
    expect(chip.images).toHaveLength(1)
  })

  it('names a wordless region by its queries', () => {
    const chip = describeSelection({
      kind: 'region',
      rect: { x: 0, y: 0, width: 1, height: 1 },
      text: '',
      queries: ['a', 'b'],
      queries_omitted: 3,
      keys: [],
    })
    expect(chip.label).toBe('Region')
    expect(chip.excerpt).toBe('region with 2 queries · queries: a, b (+3 more queries omitted)')
  })
})

describe('quoteOf', () => {
  it('prefers the words that were selected', () => {
    expect(quoteOf({ exact: 'Revenue grew', prefix: '', suffix: '' })).toBe('Revenue grew')
    expect(
      quoteOf({ kind: 'pick', text: 'North', query: null, keys: [], chart: null, section: '' }),
    ).toBe('North')
  })
})
