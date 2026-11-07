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

  it('marks only the changed words of an edited paragraph', () => {
    const pieces = textChanges(
      `${RULES}\n\n${CHECK}`,
      `${RULES}\n\n${CHECK.replace('write', 'payment')}`,
    )
    expect(pieces?.[0]).toEqual({ kind: 'gap' })
    const edited = pieces?.[1]
    expect(edited?.kind).toBe('edited')
    const changed =
      edited?.kind === 'edited' ? edited.parts.filter((part) => part.kind !== 'same') : []
    expect(changed).toEqual([
      { kind: 'removed', text: 'write,' },
      { kind: 'added', text: 'payment,' },
    ])
  })
})
