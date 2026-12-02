import { describe, expect, it } from 'vitest'
import { flatRows, schemaOf, type OutputRow } from './OutputFields'

const SCHEMA = {
  summary: 'string',
  'score?': 'integer',
  ok: 'bool',
  tags: ['string'],
  severity: ['low', 'medium', 'high'],
}

function entries(rows: OutputRow[], edit: (row: OutputRow) => Record<string, string> = () => ({})) {
  return rows.map((row) => ({
    row,
    values: {
      name: row.name,
      type: row.type,
      words: row.words,
      required: row.required ? 'true' : 'false',
      ...edit(row),
    },
  }))
}

describe('output fields as rows', () => {
  it('reads a flat schema into rows and writes the same schema back', () => {
    const rows = flatRows(SCHEMA)!
    expect(rows.map((row) => [row.name, row.type, row.required])).toEqual([
      ['summary', 'string', true],
      ['score', 'int', false],
      ['ok', 'bool', true],
      ['tags', 'list', true],
      ['severity', 'enum', true],
    ])
    expect(rows[4]!.words).toBe('low, medium, high')
    expect(schemaOf(entries(rows))).toEqual(SCHEMA)
    expect(JSON.stringify(schemaOf(entries(rows)))).toBe(JSON.stringify(SCHEMA))
  })

  it('writes what was changed in a row', () => {
    const rows = flatRows(SCHEMA)!
    const changed = entries(rows, (row): Record<string, string> =>
      row.name === 'score'
        ? { type: 'number', required: 'true' }
        : row.name === 'severity'
          ? { words: 'low, high' }
          : {},
    )
    expect(schemaOf(changed)).toEqual({
      summary: 'string',
      score: 'number',
      ok: 'bool',
      tags: ['string'],
      severity: ['low', 'high'],
    })
    expect(schemaOf([])).toBeNull()
  })

  it('leaves deeper schemas to the YAML', () => {
    expect(flatRows(undefined)).toEqual([])
    expect(flatRows({ problem: { text: 'string' } })).toBeNull()
    expect(flatRows({ rows: [{ id: 'string' }] })).toBeNull()
    expect(flatRows({ ids: ['int'] })).toBeNull()
    expect(flatRows('string')).toBeNull()
  })
})
