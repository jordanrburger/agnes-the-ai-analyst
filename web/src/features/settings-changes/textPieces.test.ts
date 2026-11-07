import { describe, expect, it } from 'vitest'
import { textChanges } from './textPieces'

const RULES = 'You answer questions about revenue from the Sales data.'
const CHECK = 'Before acting, check with me: before any write, send or delete.'

describe('textChanges', () => {
  it('shows only the added paragraph, with the unchanged text folded', () => {
    const before = `${RULES}\n\n${CHECK}`
    const after = `${RULES}\n\nAlways round revenue to whole dollars.\n\n${CHECK}`
    expect(textChanges(before, after)).toEqual([
      { kind: 'gap' },
      { kind: 'added', text: 'Always round revenue to whole dollars.' },
      { kind: 'gap' },
    ])
  })

  it('marks a changed phrase as one struck run followed by its replacement', () => {
    const rule = 'Lead with the number, then one or two lines of context.'
    const pieces = textChanges(
      `${RULES}\n\n${rule}`,
      `${RULES}\n\n${rule.replace('one or two lines', 'exactly one line')}`,
    )
    expect(pieces).toEqual([
      { kind: 'gap' },
      {
        kind: 'edited',
        parts: [
          { kind: 'same', text: 'Lead' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'with' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'the' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'number,' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'then' },
          { kind: 'same', text: ' ' },
          { kind: 'removed', text: 'one or two lines' },
          { kind: 'same', text: ' ' },
          { kind: 'added', text: 'exactly one line' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'of' },
          { kind: 'same', text: ' ' },
          { kind: 'same', text: 'context.' },
        ],
      },
    ])
  })
})
