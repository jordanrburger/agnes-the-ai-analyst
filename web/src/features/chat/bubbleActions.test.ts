import { describe, expect, it } from 'vitest'
import { CITE_PREFIX } from './answerCard'
import { bubbleTarget } from './bubbleActions'

describe('bubble targets', () => {
  it('quote what the bubble says, without source markers or citation links, keyed on the transcript', () => {
    const raw = 'Refunds are not netted out yet. [source: refunds]'
    const target = bubbleTarget('t1', raw, 'Refunds are not netted out yet.')
    expect(target?.text).toBe('Refunds are not netted out yet.')
    expect(target?.anchor).toBe(bubbleTarget('t1', raw)?.anchor)
    expect(bubbleTarget('t1', `Revenue grew 8 %. [Orders](${CITE_PREFIX}0)`)?.text).toBe(
      'Revenue grew 8 %.',
    )
    expect(
      bubbleTarget(
        't1',
        `Use \`[\` to start a class.\nOrders holds raw values. [Orders \\[EU\\]](${CITE_PREFIX}0)`,
      )?.text,
    ).toBe('Use `[` to start a class.\nOrders holds raw values.')
  })
})
