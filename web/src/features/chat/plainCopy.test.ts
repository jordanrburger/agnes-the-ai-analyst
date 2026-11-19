import { describe, expect, it } from 'vitest'
import { plainAnswerText } from './plainCopy'

describe('plain answer text', () => {
  it('drops markdown symbols so a Slack or email paste reads cleanly', () => {
    expect(
      plainAnswerText(
        '## Top customers\n\n**Northwind** grew the most, see [the report](https://example.com/r).\n\n| Customer | Growth |\n| --- | ---: |\n| Northwind | +182k |\n| Globex | +111k |\n\n- one `item`',
      ),
    ).toBe(
      'Top customers\n\nNorthwind grew the most, see the report (https://example.com/r).\n\nCustomer\tGrowth\nNorthwind\t+182k\nGlobex\t+111k\n\n- one item',
    )
  })

  it('keeps list bullets and plain asterisks that are not emphasis', () => {
    expect(plainAnswerText('* first\n* second\n2 * 3 = 6')).toBe('* first\n* second\n2 * 3 = 6')
  })
  it('keeps code exactly as written', () => {
    expect(
      plainAnswerText(
        'Use `__init__` and `SELECT COUNT(*) FROM a`.\n\n```python\n# set up\nx = a * b * c\n```',
      ),
    ).toBe('Use __init__ and SELECT COUNT(*) FROM a.\n\n# set up\nx = a * b * c')
  })
})
