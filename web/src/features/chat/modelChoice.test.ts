import { describe, expect, it } from 'vitest'
import { cacheIsWarm } from './modelChoice'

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
