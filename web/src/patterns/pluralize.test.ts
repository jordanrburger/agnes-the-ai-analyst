import { describe, expect, it } from 'vitest'
import { pluralize, pluralWord } from './pluralize'

describe('pluralize', () => {
  it('puts the count before the word that agrees with it', () => {
    expect(pluralize(1, 'table')).toBe('1 table')
    expect(pluralize(0, 'table')).toBe('0 tables')
    expect(pluralize(3, 'person', 'people')).toBe('3 people')
  })

  it('formats the count in the locale', () => {
    expect(pluralize(12345, 'row')).toBe(`${(12345).toLocaleString()} rows`)
  })

  it('picks the word alone', () => {
    expect(pluralWord(1, 'is', 'are')).toBe('is')
    expect(pluralWord(2, 'is', 'are')).toBe('are')
    expect(pluralWord(1.5, 'hour')).toBe('hours')
  })
})
