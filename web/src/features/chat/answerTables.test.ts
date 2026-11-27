import { describe, expect, it } from 'vitest'
import {
  answerExtras,
  answerTableOf,
  keyNumberOf,
  tableCsv,
  tableFileName,
  tableTsv,
  writtenOut,
} from './answerTables'
import type { ToolPart } from './model'
import {
  allQueryAccessOffers,
  queryAccessOffersOf,
} from '../package-access/packageAccessCardResult'
import { formatAbsolute, formatMonth } from '../../patterns/timeFormat'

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

  it('reads a key number from one cell or from one row with labels beside it', () => {
    const cell = answerTableOf(lookup({ columns: ['sessions'], rows: [[42]] }))
    expect(cell && keyNumberOf(cell)).toEqual({ value: 42, column: 'sessions', labels: [] })
    const month = answerTableOf(
      lookup({ columns: ['month', 'mrr'], rows: [['2026-10-01 00:00:00', 997191.41]] }),
    )
    expect(month && keyNumberOf(month)).toMatchObject({ value: 997191.41, column: 'mrr' })
    expect(month && keyNumberOf(month)?.labels).toEqual([formatMonth('2026-10-01')])
    const day = answerTableOf(lookup({ columns: ['day', 'orders'], rows: [['2026-10-14', 31]] }))
    expect(day && keyNumberOf(day)?.labels).toEqual([
      formatAbsolute('2026-10-14', { dateOnly: true }),
    ])
    const odd = answerTableOf(lookup({ columns: ['month', 'mrr'], rows: [['2026-13-01', 5]] }))
    expect(odd && keyNumberOf(odd)?.labels).toEqual(['2026-13-01'])
    const partial = answerTableOf(
      lookup({ columns: ['month', 'mrr'], rows: [['2026-10-01', 5]], truncated: true }),
    )
    expect(partial && keyNumberOf(partial)).toBeNull()
    const partialCell = answerTableOf(lookup({ columns: ['n'], rows: [[7]], truncated: true }))
    expect(partialCell && keyNumberOf(partialCell)).toMatchObject({ value: 7 })
    const two = answerTableOf(lookup({ columns: ['new', 'churned'], rows: [[12, 3]] }))
    expect(two && keyNumberOf(two)).toBeNull()
    const year = answerTableOf(lookup({ columns: ['year', 'deals'], rows: [[2026, 40]] }))
    expect(year && keyNumberOf(year)).toMatchObject({ value: 40, labels: ['2026'] })
  })

  it('skips a table the answer already wrote out', () => {
    const table = answerTableOf(lookup(rows))
    expect(table && writtenOut(table, '| Country | Sessions |\n|---|---|\n| CZ | 1204 |')).toBe(
      true,
    )
    expect(table && writtenOut(table, 'CZ leads with 1204 sessions.')).toBe(false)
    const fence = (viewRows: object[]) =>
      `CZ leads.\n\n\`\`\`agnes-view\n${JSON.stringify({
        blocks: [
          {
            type: 'table',
            columns: [{ key: 'country' }, { key: 'sessions', kind: 'number' }],
            rows: viewRows,
          },
        ],
      })}\n\`\`\``
    const both = [
      { country: 'CZ', sessions: 1204 },
      { country: 'DE, AT', sessions: 998 },
    ]
    expect(table && writtenOut(table, fence(both))).toBe(true)
    expect(table && writtenOut(table, fence(both.slice(0, 1)))).toBe(false)
    const grouped = `CZ leads.\n\n\`\`\`agnes-view\n${JSON.stringify({
      blocks: [
        {
          type: 'table',
          columns: [{ key: 'country' }, { key: 'sessions' }],
          rows: both.slice(0, 1),
        },
        { type: 'table', columns: [{ key: 'country' }, { key: 'sessions' }], rows: both.slice(1) },
      ],
    })}\n\`\`\``
    expect(table && writtenOut(table, grouped)).toBe(true)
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
    const metrics = (value: number) =>
      `There are 1,204.\n\n\`\`\`agnes-view\n${JSON.stringify({ blocks: [{ type: 'metrics', items: [{ label: 'Sessions', value }] }] })}\n\`\`\``
    expect(answerExtras([{ key: 's1', parts: [count] }], metrics(1204)).get('s1')).toBeUndefined()
    expect(answerExtras([{ key: 's1', parts: [count] }], metrics(99)).get('s1')?.[0]?.kind).toBe(
      'number',
    )
    const hidden = `There are 1,204.\n\n\`\`\`agnes-view\n${JSON.stringify({ blocks: [{ type: 'table', columns: [{ key: 'name' }], rows: [{ name: 'CZ', n: 1204 }] }] })}\n\`\`\``
    expect(answerExtras([{ key: 's1', parts: [count] }], hidden).get('s1')?.[0]?.kind).toBe(
      'number',
    )
    const record = lookup(
      { columns: ['month', 'mrr'], rows: [['2026-10', 5]] },
      { tool_use_id: 'm' },
    )
    const recordWithBreakdown = answerExtras([{ key: 's1', parts: [record, breakdown] }], '')
    expect(recordWithBreakdown.get('s1')?.map((extra) => extra.kind)).toEqual(['table', 'table'])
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

  it('draws no figure for a restricted result that is empty or all zero, and offers its package once', () => {
    const row_scope = {
      policied_tables: ['orders'],
      restricted_tables: [
        {
          table: 'orders',
          restricted_by: 'policy',
          state: 'no_access',
          request_access_packages: [{ slug: 'finance', name: 'Finance', url: 'https://x/p' }],
        },
      ],
    }
    const zero = lookup({ columns: ['n'], rows: [[0]], row_scope })
    expect(answerTableOf(zero)).toBeNull()
    expect(answerTableOf(lookup({ columns: ['n'], rows: [[7]], row_scope }))).not.toBeNull()
    expect(queryAccessOffersOf(zero)).toEqual([
      { slug: 'finance', name: 'Finance', tables: ['orders'] },
    ])
    expect(queryAccessOffersOf(lookup({ columns: ['n'], rows: [[0]] }))).toEqual([])
  })

  it('draws no figure and offers no card for a restricted entry without packages', () => {
    const row_scope = {
      policied_tables: ['orders'],
      restricted_tables: [{ table: 'orders', restricted_by: 'policy', state: 'no_access' }],
    }
    const zero = lookup({ columns: ['n'], rows: [[0]], row_scope })
    expect(answerTableOf(zero)).toBeNull()
    expect(queryAccessOffersOf(zero)).toEqual([])
    const labelled = lookup({ columns: ['region', 'n'], rows: [['EU', 0]], row_scope })
    expect(answerTableOf(labelled)).toBeNull()
    const partial = {
      policied_tables: ['orders'],
      restricted_tables: [{ table: 'orders', restricted_by: 'policy', state: 'partial' }],
    }
    const readable = lookup({
      columns: ['status', 'code'],
      rows: [['Pending', 0]],
      row_scope: partial,
    })
    expect(answerTableOf(readable)).not.toBeNull()
  })

  it('reads the [restricted] lines of a Bash agnes query: no figure, and the package offered', () => {
    const line = (table: string) =>
      `[restricted] [{"table":"${table}","state":"no_access","card":"request","packages":[{"slug":"finance","name":"Finance"}]}]`
    const grid = '┏━━━┓\n┃ n ┃\n┡━━━┩\n│ 0 │\n└───┘'
    const sql = 'agnes query "SELECT COUNT(*) AS n FROM orders"'
    const bash = (command: string, result: unknown) =>
      lookup(result, { tool: 'Bash', args: { command } })

    const unrestricted = bash(sql, grid)
    expect(answerTableOf(unrestricted)).not.toBeNull()

    const zero = bash(sql, `${grid}\n${line('orders')}`)
    expect(answerTableOf(zero)).toBeNull()
    expect(queryAccessOffersOf(zero)).toEqual([
      { slug: 'finance', name: 'Finance', tables: ['orders'] },
    ])

    const split = bash(sql, { stdout: grid, stderr: line('orders') })
    expect(answerTableOf(split)).toBeNull()
    expect(queryAccessOffersOf(split)).toHaveLength(1)

    const several = bash(
      'agnes describe orders',
      `${line('orders')}\n[restricted] [not json]\n${line('budgets')}`,
    )
    expect(queryAccessOffersOf(several)).toEqual([
      { slug: 'finance', name: 'Finance', tables: ['orders', 'budgets'] },
    ])

    expect(queryAccessOffersOf(bash('cat notes.txt', line('orders')))).toEqual([])
    expect(queryAccessOffersOf(bash(sql, '[restricted] [not json]'))).toEqual([])
  })

  it('reads row_scope from the sample of an MCP describe result', () => {
    const describeResult = {
      schema: { table_id: 'orders' },
      sample: {
        rows: [],
        row_scope: {
          restricted_tables: [
            {
              table: 'orders',
              state: 'no_access',
              request_access_packages: [{ slug: 'finance', name: 'Finance' }],
            },
          ],
        },
      },
    }
    const part = lookup(describeResult, {
      tool: 'mcp__agnes__describe',
      args: { table_id: 'orders' },
    })
    expect(queryAccessOffersOf(part)).toEqual([
      { slug: 'finance', name: 'Finance', tables: ['orders'] },
    ])
  })

  it('offers one card per package with the union of restricted tables not covered by an explicit card', () => {
    const scope = (table: string) => ({
      restricted_tables: [
        { table, request_access_packages: [{ slug: 'finance', name: 'Finance' }] },
      ],
    })
    const query = (id: string, table: string) =>
      lookup({ columns: ['n'], rows: [[0]], row_scope: scope(table) }, { tool_use_id: id })
    const offer = lookup(
      {
        status: 'shown',
        package_access_card: {
          kind: 'request_access',
          destination: 'url',
          package: { slug: 'finance', name: 'Finance', url: 'https://x/p' },
          tables: [{ id: 'orders', name: 'orders', state: 'no_access' }],
        },
      },
      { tool: 'mcp__agnes-foundation__package_access_offer', tool_use_id: 'o1' },
    )
    expect(allQueryAccessOffers([query('a', 'orders'), query('b', 'refunds')])).toMatchObject([
      { offer: { slug: 'finance', tables: ['orders', 'refunds'] } },
    ])
    expect(
      allQueryAccessOffers([query('a', 'orders'), query('b', 'refunds'), offer]),
    ).toMatchObject([{ offer: { slug: 'finance', tables: ['refunds'] } }])
    expect(allQueryAccessOffers([query('a', 'orders'), offer])).toEqual([])
  })
})
