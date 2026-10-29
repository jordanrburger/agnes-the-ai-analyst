import { describe, expect, it } from 'vitest'
import type { Suggestion } from './api'
import { NEWCOMER_STARTERS, pickStarters, PROMPTS_SHOWN } from './starters'

const GENERIC = [
  { id: 'summarize', label: 'Summarize a document', description: 'Key points' },
  { id: 'explain-metric', label: 'Explain a metric or term', description: 'Definitions' },
  { id: 'find-owner', label: 'Find an owner or expert', description: 'Owners' },
] as Suggestion[]

const NOW = new Date('2026-10-22T09:00:00Z')
const chat = (id: string) => ({ id, title: `Question ${id}`, message_count: 4 })

describe('pickStarters', () => {
  it('opens gently for someone new', () => {
    const shown = pickStarters({ pins: [], results: [], chats: [], generic: GENERIC, now: NOW })
    expect(shown.map((s) => s.id)).toEqual([
      NEWCOMER_STARTERS[0]!.id,
      NEWCOMER_STARTERS[1]!.id,
      expect.any(String),
    ])
  })

  it('uses the role-aware set once someone has been asking', () => {
    const shown = pickStarters({
      pins: [],
      results: [],
      chats: [chat('a'), chat('b'), chat('c')],
      generic: GENERIC,
      now: NOW,
    })
    expect(shown).toHaveLength(PROMPTS_SHOWN)
    expect(shown.every((s) => GENERIC.some((g) => g.id === s.id))).toBe(true)
  })

  it('never shows the same question twice', () => {
    const shown = pickStarters({
      pins: [],
      results: [],
      chats: [],
      generic: [
        { id: 'dup', label: 'What can you help me with here?', description: '' },
      ] as Suggestion[],
      now: NOW,
    })
    expect(new Set(shown.map((s) => s.label.toLowerCase())).size).toBe(shown.length)
  })
})
