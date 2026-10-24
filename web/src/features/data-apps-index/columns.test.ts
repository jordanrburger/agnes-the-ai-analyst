import { describe, expect, it } from 'vitest'
import { plainDescription } from './columns'

describe('plainDescription', () => {
  it('keeps characters that are not Markdown markers', () => {
    const text = 'Reads sales_by_region and fct_orders; revenue > 5 and cost < 3; a*b. **Total**'
    expect(plainDescription(text)).toBe(
      'Reads sales_by_region and fct_orders; revenue > 5 and cost < 3; a*b. Total',
    )
  })

  it('removes the Markdown markers around the text', () => {
    const text = [
      '# Sales',
      '> **Bold with *emphasis***, _italic_, `code`, ~~old~~ and [docs](https://x.test)',
      '',
      '- one',
      '- *two',
      '  lines*',
      '',
      '![Sales chart][chart]',
      '',
      '[chart]: https://x.test/chart.png',
      '',
      'Daily totals[^1].',
      '',
      '[^1]: Refreshed at midnight.',
    ].join('\n')
    expect(plainDescription(text)).toBe(
      'Sales Bold with emphasis, italic, code, old and docs one two lines Sales chart Daily totals.',
    )
  })
})
