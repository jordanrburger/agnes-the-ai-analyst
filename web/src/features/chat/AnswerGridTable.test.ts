import { describe, expect, it } from 'vitest'
import { dataTableOf, type GridNode } from './AnswerGridTable'

const text = (value: string): GridNode => ({ type: 'text', value })
const cell = (tagName: 'th' | 'td', value: string): GridNode => ({
  type: 'element',
  tagName,
  children: [text(value)],
})
const row = (tagName: 'th' | 'td', values: string[]): GridNode => ({
  type: 'element',
  tagName: 'tr',
  children: values.map((value) => cell(tagName, value)),
})
const grid = (head: string[], body: string[][]): GridNode => ({
  type: 'element',
  tagName: 'table',
  children: [
    { type: 'element', tagName: 'thead', children: [row('th', head)] },
    { type: 'element', tagName: 'tbody', children: body.map((values) => row('td', values)) },
  ],
})

describe('dataTableOf', () => {
  it('treats a table with a number column as data', () => {
    const table = dataTableOf(
      grid(
        ['Client', 'Price'],
        [
          ['Northwind Parts', '$47,500'],
          ['Harbor Supply', '$125,000'],
        ],
      ),
    )
    expect(table?.columns).toEqual(['Client', 'Price'])
    expect(table?.rows[1]).toEqual({ Client: 'Harbor Supply', Price: '$125,000' })
  })

  it('leaves a table of words alone', () => {
    expect(
      dataTableOf(
        grid(
          ['Detail', 'Note'],
          [
            ['Scope', 'PATs are per instance'],
            ['Expiry', 'Mint a new one'],
          ],
        ),
      ),
    ).toBeNull()
  })

  it('reads percentages and currency codes as numbers', () => {
    expect(
      dataTableOf(
        grid(
          ['Service', 'Share'],
          [
            ['Compute', '63%'],
            ['Storage', '1.2M CZK'],
          ],
        ),
      ),
    ).not.toBeNull()
  })

  it('needs at least one body row', () => {
    expect(dataTableOf(grid(['A', 'B'], []))).toBeNull()
  })
})
