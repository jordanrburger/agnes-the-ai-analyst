import { describe, expect, it } from 'vitest'
import {
  applyFacets,
  appliedCount,
  chipValues,
  countText,
  facetOptions,
  countedRelaxSuggestion,
  relaxSuggestion,
  type Facet,
} from './facets'

interface Row {
  name: string
  shared: string
  tier: string[]
  cat: string
}
const rows: Row[] = [
  { name: 'a', shared: 'Shared', tier: ['Automatic'], cat: 'Finance' },
  { name: 'b', shared: 'Shared', tier: ['Automatic', 'Optional'], cat: '' },
  { name: 'c', shared: 'Not shared', tier: [], cat: 'Sales' },
]
const shared: Facet<Row> = { key: 'shared', label: 'Sharing', values: (r) => [r.shared] }
const tier: Facet<Row> = {
  key: 'tier',
  label: 'Access for any group',
  values: (r) => r.tier,
  multi: true,
}
const cat: Facet<Row> = { key: 'cat', label: 'Category', values: (r) => (r.cat ? [r.cat] : []) }

describe('facetOptions', () => {
  it('offers only values that occur, sorted, never blank', () => {
    expect(facetOptions(rows, cat)).toEqual(['Finance', 'Sales'])
    expect(facetOptions(rows, tier)).toEqual(['Automatic', 'Optional'])
  })

  it('keeps a selected value the rows no longer carry', () => {
    expect(facetOptions(rows, cat, ['Legal', 'Sales'])).toEqual(['Finance', 'Legal', 'Sales'])
  })
})

describe('applyFacets', () => {
  it('passes every row with nothing selected', () => {
    expect(applyFacets(rows, [shared, tier], {})).toHaveLength(3)
  })
  it('ORs within a facet', () => {
    expect(applyFacets(rows, [shared], { shared: ['Shared', 'Not shared'] })).toHaveLength(3)
  })
  it('ANDs across facets', () => {
    const out = applyFacets(rows, [shared, cat], { shared: ['Shared'], cat: ['Finance'] })
    expect(out.map((r) => r.name)).toEqual(['a'])
  })
  it('matches a multi facet when any of the row values is selected', () => {
    expect(applyFacets(rows, [tier], { tier: ['Optional'] }).map((r) => r.name)).toEqual(['b'])
  })
  it('drops a row with no value for a selected facet', () => {
    expect(applyFacets(rows, [tier], { tier: ['Automatic'] }).map((r) => r.name)).toEqual([
      'a',
      'b',
    ])
  })
})

describe('wording copied from filter_toolbar.js', () => {
  it('counts', () => {
    expect(countText(3, 3, 'package')).toBe('3 packages')
    expect(countText(1, 1, 'package')).toBe('1 package')
    expect(countText(1, 3, 'package')).toBe('1 of 3 packages')
  })
  it('collapses chip values past three', () => {
    expect(chipValues(['a', 'b'])).toBe('a, b')
    expect(chipValues(['a', 'b', 'c', 'd', 'e'])).toBe('a, b, c +2')
  })
  it('counts applied values, not facets', () => {
    expect(appliedCount({ shared: ['Shared'], tier: ['Automatic', 'Optional'], cat: [] })).toBe(3)
  })
})

describe('relaxSuggestion', () => {
  it('suggests dropping the facet that frees the most rows', () => {
    const picked = { shared: ['Not shared'], cat: ['Finance'] }
    const suggestion = relaxSuggestion(rows, [shared, cat], picked)
    expect(suggestion).toMatchObject({
      facetKey: 'shared',
      total: 1,
      selection: { cat: ['Finance'] },
    })
    expect(suggestion?.label).toBe('“Sharing: Not shared”')
  })

  it('offers nothing when no single facet is to blame, or when told to skip it', () => {
    expect(
      relaxSuggestion(rows, [shared, cat], { shared: ['Nope'], cat: ['Nope'] }),
    ).toBeUndefined()
    expect(
      relaxSuggestion(rows, [shared, cat], { cat: ['Sales'] }, (f) => f.key === 'cat'),
    ).toBeUndefined()
  })
})

describe('countedRelaxSuggestion', () => {
  it('adds up the server counts of a facet whose counts cover the list, and only such a facet', () => {
    const status = { ...shared, key: 'status', label: 'Status', counts: { open: 0, done: 2 } }
    const picked = { status: ['open'] }
    expect(countedRelaxSuggestion([{ ...status, countsCover: true }], picked)).toMatchObject({
      facetKey: 'status',
      total: 2,
      selection: {},
    })
    expect(countedRelaxSuggestion([status], picked)).toBeUndefined()
  })
})

describe('countText with an irregular plural', () => {
  it('uses the given plural form', () => {
    expect(countText(2, 2, 'person', 'people')).toBe('2 people')
    expect(countText(1, 3, 'person', 'people')).toBe('1 of 3 people')
    expect(countText(1, 1, 'person', 'people')).toBe('1 person')
  })
})
