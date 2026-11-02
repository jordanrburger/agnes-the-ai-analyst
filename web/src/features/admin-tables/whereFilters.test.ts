import { describe, expect, it } from 'vitest'
import { EMPTY_RANGE, draftFromJson, jsonFromDraft } from './whereFilters'

describe('where-filter builder model', () => {
  it('builds the Storage API filter JSON from rows and a date range', () => {
    const json = jsonFromDraft({
      rows: [
        { column: 'country', operator: 'eq', values: 'CZ, SK' },
        { column: '', operator: 'eq', values: 'ignored' },
        { column: 'status', operator: 'ne', values: '' },
      ],
      range: { column: 'date', from: '{{last_3_months}}', to: '{{today}}' },
    })
    expect(JSON.parse(json)).toEqual([
      { column: 'country', operator: 'eq', values: ['CZ', 'SK'] },
      { column: 'date', operator: 'ge', values: ['{{last_3_months}}'] },
      { column: 'date', operator: 'le', values: ['{{today}}'] },
    ])
    expect(jsonFromDraft({ rows: [], range: EMPTY_RANGE })).toBe('')
  })

  it('reads stored filters back into rows, and leaves comma values to raw JSON', () => {
    expect(
      draftFromJson('[{"column":"country","operator":"eq","values":["CZ","SK"]}]').rows,
    ).toEqual([{ column: 'country', operator: 'eq', values: 'CZ, SK' }])
    expect(
      draftFromJson('[{"column":"name","operator":"eq","values":["Doe, Jane"]}]').rawOnly,
    ).toBe(true)
    expect(draftFromJson('not json').rawOnly).toBe(true)
    expect(draftFromJson('[{"column":"status","operator":"eq","values":[]}]').rawOnly).toBe(true)
    expect(draftFromJson('[{"operator":"eq","values":["x"]}]').rawOnly).toBe(true)
  })
})
