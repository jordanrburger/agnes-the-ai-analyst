import { describe, expect, it } from 'vitest'
import { chatFileFrom, mergePatch, patchNote, readable, turnFailure } from './conversation'
import { makeDraft } from './model'

const quiet = { timedOut: false, stopped: false }

describe('a turn landing on the panel', () => {
  it('fills empty fields, keeps what the author changed, and offers over work when a file rode the turn', () => {
    const sent = { ...makeDraft(), body: 'mine', name: '' }
    const current = { ...sent, description: 'typed while waiting' }
    const merge = mergePatch(
      current,
      sent,
      { name: 'from-turn', description: 'theirs', body: 'rewritten' },
      null,
      true,
    )
    expect(merge.draft).toMatchObject({
      name: 'from-turn',
      description: 'typed while waiting',
      body: 'mine',
    })
    expect(merge.applied).toEqual(['name'])
    expect(merge.kept).toEqual(['description'])
    expect(merge.offered).toEqual({ body: 'rewritten' })
    expect(patchNote(merge.applied, merge.kept)).not.toBe(patchNote([], []))
  })

  it('never writes the field under the caret', () => {
    const draft = { ...makeDraft(), name: 'a' }
    expect(mergePatch(draft, draft, { name: 'b' }, 'name', false).kept).toEqual(['name'])
  })
})

describe('files and failures', () => {
  it('refuses what it cannot read and clips what it can', () => {
    expect(readable(new File(['x'], 'deck.pdf', { type: 'application/pdf' }))).not.toBeNull()
    expect(readable(new File(['x'], 'notes.md', { type: 'text/markdown' }))).toBeNull()
    const read = chatFileFrom('big.md', 'a'.repeat(25000))
    expect(read).toMatchObject({ truncated: true, totalChars: 25000 })
  })

  it('names the failure the author can act on', () => {
    expect(
      turnFailure(null, 503, { kind: 'builder_llm_unavailable', hint: 'No model.' }, quiet),
    ).toMatchObject({ kind: 'llm_unavailable', message: 'No model.' })
    expect(turnFailure(null, null, undefined, { ...quiet, stopped: true }).kind).toBe('stopped')
    expect(turnFailure(new TypeError('Failed to fetch'), null, undefined, quiet).kind).toBe(
      'offline',
    )
  })
})
