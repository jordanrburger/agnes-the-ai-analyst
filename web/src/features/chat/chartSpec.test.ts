import { describe, expect, it } from 'vitest'
import { answerPieces, chartSpecOf, fencedChartOf } from './chartSpec'

const bar = JSON.stringify({
  data: {
    values: [
      { month: 'Jul', revenue: 120 },
      { month: 'Aug', revenue: 90 },
    ],
  },
  semantic_types: { month: 'Category', revenue: 'Amount' },
  chart_spec: {
    chartType: 'Bar Chart',
    title: 'Revenue per month',
    encodings: { x: { field: 'month' }, y: { field: 'revenue' } },
  },
})

describe('chartSpecOf', () => {
  it('reads a single-series bar chart', () => {
    expect(chartSpecOf(bar)).toMatchObject({
      kind: 'bar',
      title: 'Revenue per month',
      xKey: 'month',
      series: ['revenue'],
      unit: 'amount',
      data: [
        { month: 'Jul', revenue: 120 },
        { month: 'Aug', revenue: 90 },
      ],
    })
  })

  it('pivots a colour channel into series', () => {
    const spec = chartSpecOf(
      JSON.stringify({
        data: {
          values: [
            { month: 'Jul', region: 'CZ', revenue: 10 },
            { month: 'Jul', region: 'DE', revenue: 8 },
            { month: 'Aug', region: 'CZ', revenue: 12 },
          ],
        },
        chart_spec: {
          chartType: 'Line Chart',
          encodings: { x: { field: 'month' }, y: { field: 'revenue' }, color: { field: 'region' } },
        },
      }),
    )
    expect(spec?.kind).toBe('line')
    expect(spec?.series).toEqual(['CZ', 'DE'])
    expect(spec?.data).toEqual([
      { month: 'Jul', CZ: 10, DE: 8 },
      { month: 'Aug', CZ: 12 },
    ])
    expect(spec?.columns).toEqual(['month', 'region', 'revenue'])
  })

  it('reads a pie from size and colour', () => {
    const spec = chartSpecOf(
      JSON.stringify({
        data: {
          values: [
            { engine: 'Snowflake', rows: 7 },
            { engine: 'BigQuery', rows: 3 },
          ],
        },
        semantic_types: { rows: 'Percentage' },
        chart_spec: {
          chartType: 'Pie Chart',
          encodings: { size: { field: 'rows' }, color: { field: 'engine' } },
        },
      }),
    )
    expect(spec).toMatchObject({ kind: 'pie', xKey: 'engine', series: ['rows'], unit: 'percent' })
  })

  it('leaves chart types it cannot draw to the old renderer', () => {
    const scatter = bar.replace('Bar Chart', 'Scatter Plot')
    expect(chartSpecOf(scatter)).toBeNull()
    expect(chartSpecOf('not json')).toBeNull()
  })
})

describe('answerPieces', () => {
  it('splits text around a flint fence', () => {
    const pieces = answerPieces(`Before:\n\n\`\`\`flint\n${bar}\n\`\`\`\n\nAfter.`)
    expect(pieces.map((piece) => piece.kind)).toEqual(['text', 'chart', 'text'])
  })

  it('keeps a fence it cannot read as text', () => {
    const text = 'Look:\n\n```flint\n{"broken": true}\n```\n'
    expect(answerPieces(text)).toEqual([{ kind: 'text', text }])
  })

  it('reads a sealed fence block', () => {
    expect(fencedChartOf(`\`\`\`flint\n${bar}\n\`\`\``)?.kind).toBe('bar')
  })
})
