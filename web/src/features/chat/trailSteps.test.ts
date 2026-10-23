import { describe, expect, it } from 'vitest'
import type { SourceClaim, ToolPart } from './model'
import {
  derivedClaims,
  filtersInSql,
  mergeClaims,
  queryStatement,
  tablesInSql,
  trailSteps,
} from './trailSteps'

const queryPart = (sql: string, result?: ToolPart['result']): ToolPart => ({
  type: 'tool',
  tool: 'mcp__agnes__query',
  tool_use_id: 't1',
  state: 'output-available',
  args: { sql },
  result,
})

describe('tablesInSql', () => {
  it('names real tables only, skipping CTEs, functions and literals', () => {
    const sql =
      "WITH recent AS (SELECT * FROM orders WHERE note = 'from fake') " +
      'SELECT extract(year from d) FROM recent JOIN main.customers c ON 1=1, unnest(x)'
    expect(tablesInSql(sql)).toEqual(['orders', 'customers'])
  })
})

describe('filtersInSql', () => {
  it('reads the top-level WHERE up to the next clause', () => {
    expect(filtersInSql('select 1 from t where a = 1 and (b in (2,3)) group by a')).toBe(
      'a = 1 and (b in (2,3))',
    )
    expect(filtersInSql('select 1 from t')).toBe('')
  })
})

describe('queryStatement', () => {
  it('takes a Bash agnes query but refuses a compound command', () => {
    expect(queryStatement('Bash', { command: 'agnes query "select 1"' })).toBe('select 1')
    expect(queryStatement('Bash', { command: 'agnes query "select 1" && rm x' })).toBe('')
  })
})

describe('claims', () => {
  it('derives verified table claims from a query and merges without duplicates', () => {
    const steps = trailSteps([
      queryPart('select 1 from sales.orders', { rows: [[1]], columns: ['a'] }),
    ])
    expect(steps[0]).toMatchObject({ kind: 'query', rows: 1, tables: ['orders'] })
    const declared: SourceClaim[] = [{ kind: 'table', ref: 'orders', verified: false }]
    expect(mergeClaims(declared, derivedClaims(steps))).toEqual(declared)
    expect(mergeClaims([], derivedClaims(steps))).toEqual([
      { kind: 'table', ref: 'orders', verified: true },
    ])
  })
})
