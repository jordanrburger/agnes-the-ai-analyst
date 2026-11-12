import { describe, expect, it } from 'vitest'
import { gapCandidates } from './gapResolver'
import { railChange } from './railBridge'

const pkg = (id: string, inStack = false) => ({
  id,
  name: id,
  in_stack: inStack,
  resource_type: 'data_package',
})

describe('gapCandidates', () => {
  it('recommends up to four packages only while the Stack is empty', () => {
    expect(gapCandidates(['a', 'b', 'c', 'd', 'e'].map((id) => pkg(id))).map((c) => c.id)).toEqual([
      'a',
      'b',
      'c',
      'd',
    ])
    expect(gapCandidates([pkg('a', true), pkg('b')])).toEqual([])
  })
})

describe('railChange', () => {
  it('reads an archive from the rail change event', () => {
    expect(
      railChange(
        new CustomEvent('agnes:chat-session-changed', { detail: { id: 's1', archived: true } }),
      ),
    ).toEqual({ id: 's1', archived: true })
    expect(railChange(new CustomEvent('x', { detail: { title: 't' } }))).toBeNull()
  })
})
