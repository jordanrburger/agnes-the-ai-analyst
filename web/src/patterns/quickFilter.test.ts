import { describe, expect, it } from 'vitest'
import { QUICK_FILTER_THRESHOLD, foldText, matchesAllTerms } from './quickFilter'

describe('list-quick-filter: quickFilter', () => {
  it('offers the filter past six items', () => {
    expect(QUICK_FILTER_THRESHOLD).toBe(6)
  })

  it('folds case and diacritics', () => {
    expect(foldText('Sdílených ŽLUŤOUČKÝ')).toBe('sdilenych zlutoucky')
  })

  it('finds an accented word from its plain spelling', () => {
    expect(matchesAllTerms('Skupina sdílených dat', 'sdilenych')).toBe(true)
    expect(matchesAllTerms('Skupina sdilenych dat', 'sdílených')).toBe(true)
  })

  it('ignores case', () => {
    expect(matchesAllTerms('Finance Team', 'FINANCE')).toBe(true)
  })

  it('requires every whitespace-separated term', () => {
    expect(matchesAllTerms('Ada Lovelace admin', 'ada admin')).toBe(true)
    expect(matchesAllTerms('Ada Lovelace admin', '  admin   ada ')).toBe(true)
    expect(matchesAllTerms('Ada Lovelace admin', 'ada viewer')).toBe(false)
  })

  it('matches terms across the fields of a row', () => {
    expect(matchesAllTerms(['Ada', 'ada@example.com', ''], 'lovelace')).toBe(false)
    expect(matchesAllTerms(['Ada', 'ada@example.com', ''], 'ada example')).toBe(true)
  })

  it('matches everything on an empty or blank term', () => {
    expect(matchesAllTerms('anything', '')).toBe(true)
    expect(matchesAllTerms(['a', 'b'], '   ')).toBe(true)
    expect(matchesAllTerms([], '')).toBe(true)
  })
})
