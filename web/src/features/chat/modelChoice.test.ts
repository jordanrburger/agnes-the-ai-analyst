import { describe, expect, it } from 'vitest'
import { cacheIsWarm, refusalCopy } from './modelChoice'

describe('cacheIsWarm', () => {
  const answered = Date.parse('2026-11-11T10:00:00Z')

  it('is warm until the cache window after the last answer has passed', () => {
    expect(cacheIsWarm(answered, answered + 299_000, 300)).toBe(true)
    expect(cacheIsWarm(answered, answered + 300_000, 300)).toBe(false)
  })

  it('is cold for a conversation with no answer yet and with no window', () => {
    expect(cacheIsWarm(0, answered, 300)).toBe(false)
    expect(cacheIsWarm(answered, answered + 1_000, 0)).toBe(false)
  })
})

describe('refusalCopy', () => {
  it('says why a change was refused and falls back to a retry for an unknown reason', () => {
    expect(refusalCopy('turn_in_progress')).not.toBe(refusalCopy('model_not_allowed'))
    expect(refusalCopy('')).toBe(refusalCopy('something_else'))
  })
})
