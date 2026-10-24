import { describe, expect, it } from 'vitest'
import { plainDescription } from './columns'

describe('plainDescription', () => {
  it('keeps characters that are not Markdown markers', () => {
    expect(
      plainDescription('Reads sales_by_region and fct_orders; revenue > 5 and cost < 3; a*b. **Total**'),
    ).toBe('Reads sales_by_region and fct_orders; revenue > 5 and cost < 3; a*b. Total')
  })

  it('removes the Markdown markers around the text', () => {
    expect(
      plainDescription('# Sales\n> **Bold**, _italic_, `code`, ~~old~~ and [docs](https://x.test)'),
    ).toBe('Sales Bold, italic, code, old and docs')
  })
})
