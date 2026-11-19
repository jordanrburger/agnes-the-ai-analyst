import { describe, expect, it } from 'vitest'
import { textTableOf } from './textTables'

describe('textTableOf', () => {
  it('reads a box-drawn console table and drops the type row', () => {
    const text = [
      '┌─────────┬─────────┐',
      '│ region  │ revenue │',
      '│ varchar │ int64   │',
      '├─────────┼─────────┤',
      '│ CZ      │ 1,204   │',
      '│ DE      │ 998     │',
      '└─────────┴─────────┘',
    ].join('\n')
    expect(textTableOf(text)).toEqual({
      columns: ['region', 'revenue'],
      rows: [
        { region: 'CZ', revenue: 1204 },
        { region: 'DE', revenue: 998 },
      ],
    })
  })

  it('reads a heavy-border table without a type row', () => {
    const text = [
      '┏━━━━━━┳━━━━━━┓',
      '┃ id   ┃ rows ┃',
      '┡━━━━━━╇━━━━━━┩',
      '│ a    │ 137  │',
      '└──────┴──────┘',
    ].join('\n')
    expect(textTableOf(text)?.rows).toEqual([{ id: 'a', rows: 137 }])
  })

  it('keeps a light box table row with a blank cell as its own record', () => {
    const text = [
      '┌───────────┬───────┐',
      '│ client    │ total │',
      '├───────────┼───────┤',
      '│ Acme Corp │ 1,200 │',
      '│ Holdings  │       │',
      '└───────────┴───────┘',
    ].join('\n')
    expect(textTableOf(text)?.rows).toEqual([
      { client: 'Acme Corp', total: 1200 },
      { client: 'Holdings', total: '' },
    ])
  })

  it('leaves a rich table with blank cells as console text, since a wrapped cell looks the same', () => {
    const text = [
      '┏━━━━━━━━━━━┳━━━━━━━┓',
      '┃ client    ┃ total ┃',
      '┡━━━━━━━━━━━╇━━━━━━━┩',
      '│ Northwind │ 1,200 │',
      '│ Holdings  │       │',
      '└───────────┴───────┘',
    ].join('\n')
    expect(textTableOf(text)).toBeNull()
  })

  it('never gives two columns the same name', () => {
    const text = '| a | a | a 2 |\n| --- | --- | --- |\n| 1 | 2 | 3 |'
    expect(textTableOf(text)?.columns).toEqual(['a', 'a 2', 'a 2 2'])
  })

  it('keeps leading zeros and very long numbers as text', () => {
    const text = '| zip | id |\n| --- | --- |\n| 007 | 12345678901234567890 |'
    expect(textTableOf(text)?.rows).toEqual([{ zip: '007', id: '12345678901234567890' }])
  })

  it('drops a row-count footer from a one-column table', () => {
    const text = [
      '┌───────┐',
      '│ name  │',
      '├───────┤',
      '│ a     │',
      '├───────┤',
      '│ 1000 rows (40 shown) │',
      '└───────┘',
    ].join('\n')
    expect(textTableOf(text)?.rows).toEqual([{ name: 'a' }])
  })

  it('reads a markdown pipe table', () => {
    const text = 'Result:\n\n| name | total |\n| --- | --- |\n| Acme | 12.5 |\n'
    expect(textTableOf(text)).toEqual({
      columns: ['name', 'total'],
      rows: [{ name: 'Acme', total: 12.5 }],
      clipped: false,
    })
  })

  it('keeps repeated column names apart', () => {
    const text = '| a | a |\n| --- | --- |\n| 1 | 2 |'
    expect(textTableOf(text)?.columns).toEqual(['a', 'a 2'])
  })

  it('returns null for text without a table', () => {
    expect(textTableOf('All done.')).toBeNull()
    expect(textTableOf('│ only │ a header │')).toBeNull()
  })
})
