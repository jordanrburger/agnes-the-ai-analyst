import { describe, expect, it } from 'vitest'
import type { ToolPart } from './model'
import { lastPinCandidate, pinCandidates, singleNumber, tileTitle } from './pinHome'

const queryPart = (
  sql: string,
  result: ToolPart['result'],
  state: ToolPart['state'] = 'output-available',
): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__query',
  tool_use_id: sql,
  state,
  args: { sql },
  result,
})

describe('singleNumber', () => {
  it('accepts one finite number in one row and one column', () => {
    expect(singleNumber({ columns: ['n'], rows: [[42]] })).toBe(42)
    expect(singleNumber({ columns: ['n'], rows: [{ n: 7 }] })).toBe(7)
  })

  it('refuses anything else', () => {
    expect(singleNumber({ columns: ['n'], rows: [[1], [2]] })).toBeNull()
    expect(singleNumber({ columns: ['a', 'b'], rows: [[1, 2]] })).toBeNull()
    expect(singleNumber({ columns: ['n'], rows: [['1']] })).toBeNull()
    expect(singleNumber({ columns: ['n'], rows: [[1]], truncated: true })).toBeNull()
    expect(singleNumber(null)).toBeNull()
  })
})

describe('tileTitle', () => {
  it('names the tile from a meaningful column alias', () => {
    expect(tileTitle('active_customers', 'how many?')).toBe('Active customers')
  })

  it('falls back to the question for a generic alias, trimmed', () => {
    expect(tileTitle('count', '  how   many orders? ')).toBe('how many orders?')
    expect(tileTitle('sum', 'x'.repeat(100))).toBe(`${'x'.repeat(69)}…`)
  })
})

describe('pinCandidates', () => {
  const one = { columns: ['revenue'], rows: [[10]] }

  it('keeps the last one-number query of the turn', () => {
    const parts = [
      queryPart('select 1 as revenue', one),
      queryPart('select 2 as revenue', one),
      queryPart('select a, b from t', { columns: ['a'], rows: [[1], [2]] }),
    ]
    expect(pinCandidates(parts, 'q').map((c) => c.sql)).toEqual([
      'select 1 as revenue',
      'select 2 as revenue',
    ])
    expect(lastPinCandidate(parts, 'q')).toEqual({ sql: 'select 2 as revenue', title: 'Revenue' })
  })

  it('skips errored calls and non-query tools', () => {
    const errored = queryPart('select 1', one, 'output-error')
    const other: ToolPart = { ...queryPart('select 2', one), tool: 'mcp__agnes__catalog' }
    expect(lastPinCandidate([errored, other], 'q')).toBeNull()
  })
})
