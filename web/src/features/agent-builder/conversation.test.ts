import { describe, expect, it } from 'vitest'
import {
  actOnTurnCard,
  diffShape,
  EMPTY_CARD,
  fileTurnChangedNothing,
  handEditNote,
  lineDiff,
  mergePatch,
  ownWords,
  readerProse,
  recordFileTurn,
  settleTurnCard,
  visibleStream,
  type PatchFields,
} from './conversation'

const fields = (over: Partial<PatchFields> = {}): PatchFields => ({
  name: '',
  role: '',
  instructions: '',
  tone: 'concise',
  greeting: 'Hi! How can I help?',
  knowledge: [],
  plugins: [],
  surfaces: { web: true },
  ...over,
})

const merge = (over: Partial<Parameters<typeof mergePatch>[0]>) =>
  mergePatch({
    current: fields(),
    patch: {},
    sent: fields(),
    bound: false,
    focused: null,
    held: new Set(),
    file: null,
    origin: null,
    ...over,
  })

describe('mergePatch', () => {
  it('writes a typed turn but keeps what the owner changed or is focused in', () => {
    const result = merge({
      current: fields({ role: 'mine' }),
      patch: { name: 'Sales', role: 'theirs', greeting: 'Hello' },
      focused: 'greeting',
    })
    expect(result.writes).toEqual({ name: 'Sales' })
    expect(result.kept).toEqual(['role', 'greeting'])
    expect(result.sent.name).toBe('Sales')
  })

  it('ignores instructions on a bound prompt', () => {
    expect(merge({ patch: { instructions: 'x' }, bound: true }).writes).toEqual({})
  })

  it('offers what a file would replace and fills what is empty', () => {
    const origin = fields({ instructions: 'Old text' })
    const result = merge({
      current: origin,
      sent: origin,
      origin,
      file: 'brief.md',
      patch: { instructions: 'New text', role: 'Answers HR questions', tone: 'concise' },
    })
    expect(result.writes).toEqual({ role: 'Answers HR questions' })
    expect(result.before).toEqual({ role: '' })
    expect(result.offered).toEqual({ instructions: 'New text' })
  })

  it('never lets a file switch a surface off', () => {
    const result = merge({
      current: fields({ surfaces: { web: true, slack: true } }),
      sent: fields({ surfaces: { web: true, slack: true } }),
      file: 'brief.md',
      origin: fields(),
      patch: { surfaces: { slack: false, cli: true } },
    })
    expect(result.writes.surfaces).toEqual({ web: true, slack: true, cli: true })
  })

  it('keeps an owner field instead of offering an empty replacement', () => {
    const origin = fields({ name: 'Mine' })
    const result = merge({
      current: origin,
      sent: origin,
      origin,
      file: 'a.md',
      patch: { name: '' },
    })
    expect(result.kept).toEqual(['name'])
    expect(result.offered).toEqual({})
  })
})

describe('turn card', () => {
  const origin = fields({ instructions: 'one\ntwo' })

  it('replaces, undoes back to a shut offer, and withdraws on a later edit', () => {
    let card = recordFileTurn(EMPTY_CARD, 1, 'brief.md', origin, {}, { instructions: 'one\nthree' })
    expect(card.offer?.names).toEqual(['instructions'])
    const taken = actOnTurnCard(card, 'take', origin)
    expect(taken.writes).toEqual({ instructions: 'one\nthree' })
    const after = fields({ instructions: 'one\nthree' })
    const undone = actOnTurnCard(taken.card, 'undo', after)
    expect(undone.writes).toEqual({ instructions: 'one\ntwo' })
    expect(undone.card.offer?.dismissed).toBe(true)
    expect(undone.card.offer?.viaUndo).toBe(true)
    card = settleTurnCard(undone.card, fields({ instructions: 'edited' }))
    expect(card.offer).toBeNull()
    expect(card.note).toBe(
      'Withdrew the proposal for the instructions: that field has changed since it was made.',
    )
  })

  it('says when a file turn changed nothing', () => {
    expect(fileTurnChangedNothing(EMPTY_CARD, 2, 'notes.md', []).note).toBe(
      'Nothing in the configuration changed from notes.md. Tell the builder what to take from it, or edit the configuration by hand.',
    )
  })
})

describe('text helpers', () => {
  it('diffs lines and words the shape', () => {
    expect(diffShape(lineDiff('a\nb', 'a\nc\nd'))).toBe('−1 +2 lines')
    expect(lineDiff('', 'x')?.added).toBe(1)
  })

  it('cuts what the page appended from a restored owner row', () => {
    expect(ownWords('Make it short\n\n(Edited by hand since your last reply: name → "x")')).toBe(
      'Make it short',
    )
  })

  it('strips protocol fences, half-open ones too', () => {
    expect(readerProse('Done.\n```builder_patch\n{"name":"x"}\n```\n```sources\ntable: a')).toBe(
      'Done.',
    )
    expect(visibleStream('Setting it up.\n```builder_pat')).toBe('Setting it up.\n')
  })

  it('relays hand edits and holds values too long to relay', () => {
    const relay = handEditNote(
      fields({ name: 'B', instructions: 'x'.repeat(2001) }),
      fields({ name: 'A' }),
      false,
    )
    expect(relay.note).toContain('Edited by hand since your last reply: name → "B"')
    expect(relay.held).toEqual(['instructions'])
    expect(handEditNote(fields(), null, false).note).toBe('')
  })
})
