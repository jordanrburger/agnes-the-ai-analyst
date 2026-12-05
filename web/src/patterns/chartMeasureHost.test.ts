import { afterEach, describe, expect, it } from 'vitest'
import { mountChartMeasureHost } from './chartMeasureHost'

describe('mountChartMeasureHost', () => {
  afterEach(() => {
    document.getElementById('recharts_measurement_span')?.remove()
    document.body.removeAttribute('style')
  })

  it('keeps one chart measurement span directly under the document element', () => {
    mountChartMeasureHost()
    mountChartMeasureHost()
    const spans = document.querySelectorAll('#recharts_measurement_span')
    expect(spans).toHaveLength(1)
    expect(spans[0]?.parentElement).toBe(document.documentElement)
  })

  it('measures with the typography the body gives the chart labels', () => {
    document.body.style.fontFamily = 'Roboto, sans-serif'
    document.body.style.fontSize = '16px'
    document.body.style.lineHeight = '24px'
    mountChartMeasureHost()
    const span = document.getElementById('recharts_measurement_span') as HTMLElement
    expect(span.style.fontFamily).toBe('Roboto, sans-serif')
    expect(span.style.lineHeight).toBe('1.5')
  })
})
