import { describe, expect, it } from 'vitest'
import { EMPTY_RANGE, draftFromJson, filtersProblem, jsonFromDraft } from './whereFilters'

describe('where-filter builder model', () => {
  it('builds the Storage API filter JSON from rows and a date range', () => {
    const json = jsonFromDraft({
      rows: [{ column: 'country', operator: 'eq', values: 'CZ, SK' }],
      range: { column: 'date', from: '{{last_3_months}}', to: '{{today}}' },
    })
    expect(JSON.parse(json)).toEqual([
      { column: 'country', operator: 'eq', values: ['CZ', 'SK'] },
      { column: 'date', operator: 'ge', values: ['{{last_3_months}}'] },
      { column: 'date', operator: 'le', values: ['{{today}}'] },
    ])
    expect(jsonFromDraft({ rows: [], range: EMPTY_RANGE })).toBe('')
  })

  it('keeps an unfinished row in the JSON so saving it is refused with a reason', () => {
    const json = jsonFromDraft({
      rows: [
        { column: 'country', operator: 'eq', values: 'CZ' },
        { column: '', operator: 'eq', values: 'x' },
        { column: 'status', operator: 'ne', values: '' },
      ],
      range: { column: '', from: '{{today}}', to: '' },
    })
    expect(JSON.parse(json)).toEqual([
      { column: 'country', operator: 'eq', values: ['CZ'] },
      { column: '', operator: 'eq', values: ['x'] },
      { column: 'status', operator: 'ne', values: [] },
      { column: '', operator: 'ge', values: ['{{today}}'] },
    ])
    expect(filtersProblem(json)).toBe('Every row filter needs a column and at least one value.')
    expect(filtersProblem('[{"column":"country","operator":"eq","values":["CZ"]}]')).toBeNull()
    expect(filtersProblem('')).toBeNull()
  })

  it('reads stored filters back into rows, and leaves comma values to raw JSON', () => {
    expect(
      draftFromJson('[{"column":"country","operator":"eq","values":["CZ","SK"]}]').rows,
    ).toEqual([{ column: 'country', operator: 'eq', values: 'CZ, SK' }])
    expect(
      draftFromJson('[{"values":["CZ"],"operator":"ne","column":"country"}]').rawOnly,
    ).toBe(false)
    expect(
      draftFromJson('[{"column":"name","operator":"eq","values":["Doe, Jane"]}]').rawOnly,
    ).toBe(true)
    expect(draftFromJson('not json').rawOnly).toBe(true)
    expect(draftFromJson('[{"column":"status","operator":"eq","values":[]}]').rawOnly).toBe(true)
    expect(draftFromJson('[{"operator":"eq","values":["x"]}]').rawOnly).toBe(true)
  })

  it.each([
    ['an unsupported operator', '[{"column":"status","operator":"in","values":["open"]}]'],
    ['no operator', '[{"column":"status","values":["open"]}]'],
    ['an extra key', '[{"column":"status","operator":"eq","values":["open"],"note":"x"}]'],
    ['a number value', '[{"column":"age","operator":"gt","values":[18]}]'],
    ['a value with outer spaces', '[{"column":"code","operator":"eq","values":[" A "]}]'],
  ])('keeps stored filters with %s in raw JSON, which the rows would rewrite', (_, stored) => {
    const draft = draftFromJson(stored)
    expect(draft.rawOnly).toBe(true)
    expect(draft.rows).toEqual([])
  })
})
