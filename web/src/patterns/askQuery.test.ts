import { describe, expect, it } from 'vitest'
import { looksLikeAsk, parseAsk, understood } from './askQuery'

const vocabulary = {
  kinds: { deck: 'deck', report: 'report', app: 'app', 'data file': 'files' },
  people: [
    { id: 'u-dana', name: 'Dana Novak' },
    { id: 'u-lea', name: 'Lea Moreau' },
  ],
  scopes: { mine: 'my', shared: 'sent', watching: 'watching' },
}

describe('ask or search', () => {
  it('turns a request into kinds, scope, time and the words left to search', () => {
    const intent = parseAsk('decks shared with me last month about revenue', vocabulary)
    expect(intent).toEqual({
      kinds: ['deck'],
      people: [],
      scope: 'shared',
      sinceDays: 30,
      text: 'revenue',
      explicitKind: true,
    })
    expect(understood(intent)).toBe(true)
  })

  it('finds people by full or first name and keeps unknown words as search text', () => {
    const intent = parseAsk("Dana's reports about churn this week", vocabulary)
    expect(intent.people).toEqual(['u-dana'])
    expect(intent.kinds).toEqual(['report'])
    expect(intent.sinceDays).toBe(7)
    expect(intent.text).toBe('churn')
  })

  it('ignores scopes the page does not offer and leaves plain words alone', () => {
    expect(parseAsk('archived apps', vocabulary).scope).toBeNull()
    expect(understood(parseAsk('revenue', vocabulary))).toBe(false)
    expect(looksLikeAsk('revenue')).toBe(false)
    expect(looksLikeAsk('apps I made this week')).toBe(true)
  })

  it('matches multi-word kinds before single words', () => {
    expect(parseAsk('data files from last week', vocabulary).kinds).toEqual(['files'])
  })

  it('does not hijack a plain search with a singular kind word or a lowercase name', () => {
    expect(understood(parseAsk('customer data file model', vocabulary))).toBe(false)
    expect(parseAsk('notes dana wrote', vocabulary).people).toEqual([])
    expect(parseAsk('notes from dana', vocabulary).people).toEqual(['u-dana'])
    expect(parseAsk('notes Dana wrote', vocabulary).people).toEqual(['u-dana'])
  })

  it('snaps a time phrase to the windows the page offers', () => {
    const page = { ...vocabulary, sinceBuckets: [1, 7, 30] }
    expect(parseAsk('decks from this year', page).sinceDays).toBeNull()
    expect(parseAsk('decks from the last two weeks', page).sinceDays).toBe(30)
  })

  it('reads names with accents', () => {
    const page = { ...vocabulary, people: [{ id: 'u-s', name: 'Šárka Nová' }] }
    expect(parseAsk('decks Šárka made', page).people).toEqual(['u-s'])
  })
})
