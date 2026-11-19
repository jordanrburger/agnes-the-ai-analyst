import { describe, expect, it } from 'vitest'
import {
  answerExtras,
  answerTableOf,
  isSingleValue,
  singleValueOf,
  tableCsv,
  tableFileName,
  tableTsv,
  writtenOut,
} from './answerTables'
import type { ToolPart } from './model'

const lookup = (result: unknown, extra: Partial<ToolPart> = {}): ToolPart =>
  ({
    type: 'tool',
    tool_use_id: 't1',
    tool: 'mcp__agnes__query',
    args: { sql: 'SELECT country, sessions FROM web_sessions' },
    state: 'output-available',
    result,
    ...extra,
  }) as ToolPart

const rows = {
  columns: ['country', 'sessions'],
  rows: [
    ['CZ', 1204],
    ['DE, AT', 998],
  ],
}

describe('answer tables', () => {
  it('takes the table a data lookup returned and leaves other steps alone', () => {
    const table = answerTableOf(lookup(rows))
    expect(table?.columns).toEqual(['country', 'sessions'])
    expect(table?.rows).toHaveLength(2)
    expect(answerTableOf(lookup(rows, { tool: 'mcp__agnes__catalog', args: {} }))).toBeNull()
    expect(answerTableOf(lookup(rows, { state: 'output-error' }))).toBeNull()
    expect(
      answerTableOf(lookup(rows, { tool: 'Bash', args: { command: 'agnes query "SELECT 1"' } })),
    ).not.toBeNull()
  })

  it('treats a one-cell number as a key number, not a table', () => {
    const table = answerTableOf(lookup({ columns: ['sessions'], rows: [[42]] }))
    expect(table && isSingleValue(table)).toBe(true)
    expect(table && singleValueOf(table)).toBe(42)
  })

  it('skips a table the answer already wrote out', () => {
    const table = answerTableOf(lookup(rows))
    expect(table && writtenOut(table, '| Country | Sessions |\n|---|---|\n| CZ | 1204 |')).toBe(
      true,
    )
    expect(table && writtenOut(table, 'CZ leads with 1204 sessions.')).toBe(false)
  })

  it('copies as columns and downloads as CSV with raw numbers', () => {
    const table = answerTableOf(lookup(rows))
    expect(table && tableTsv(table)).toBe('country\tsessions\nCZ\t1204\nDE, AT\t998')
    expect(table && tableCsv(table)).toBe('country,sessions\nCZ,1204\n"DE, AT",998')
    expect(tableFileName(lookup(rows))).toBe('web-sessions')
  })
  it('shows every lookup in a step group and a key number only when it stands alone', () => {
    const count = lookup({ columns: ['n'], rows: [[1204]] }, { tool_use_id: 'c' })
    const breakdown = lookup(rows, { tool_use_id: 'b' })
    const both = answerExtras([{ key: 's1', parts: [count, breakdown] }], 'Here it is.')
    expect(both.get('s1')?.map((extra) => extra.kind)).toEqual(['table'])
    const alone = answerExtras([{ key: 's1', parts: [count] }], 'There are 1,204.')
    expect(alone.get('s1')?.[0]).toMatchObject({ kind: 'number', value: 1204 })
  })

  it('says when the lookup returned only its first rows', () => {
    expect(answerTableOf(lookup({ ...rows, truncated: true }))?.truncated).toBe(true)
    expect(answerTableOf(lookup(rows))?.truncated).toBe(false)
  })

  it('skips schema checks and tables the answer rewrote with its own headers', () => {
    expect(
      answerTableOf(
        lookup({
          columns: ['column_name', 'data_type'],
          rows: [
            ['id', 'int'],
            ['name', 'text'],
          ],
        }),
      ),
    ).toBeNull()
    const table = answerTableOf(lookup(rows))
    expect(table && writtenOut(table, '| Market | Visits |\n|---|---|\n| CZ | 1,204 |')).toBe(false)
    expect(table && writtenOut(table, '| Market | Visits |\n|---|---|\n| CZ | 1204 |')).toBe(true)
  })
})

describe('spreadsheet exports', () => {
  it('keeps formula-looking cells inert but leaves negative numbers alone', () => {
    const table = {
      key: 't',
      columns: ['name', 'delta'],
      rows: [
        { name: '=HYPERLINK("x")', delta: -5 },
        { name: '@SUM(A1)', delta: '-3.5' },
        { name: 'tiny', delta: -1e-7 },
      ],
      truncated: false,
    }
    expect(tableCsv(table)).toBe(
      'name,delta\n"\'=HYPERLINK(""x"")",-5\n\'@SUM(A1),-3.5\ntiny,-1e-7',
    )
    expect(tableTsv(table).split('\n')[1]).toBe('\'=HYPERLINK("x")\t-5')
  })
})
