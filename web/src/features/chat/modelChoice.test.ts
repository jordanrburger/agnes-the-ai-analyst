import { describe, expect, it } from 'vitest'
import { HISTORY_PAGE_LIMIT, cacheIsWarm, lastAnswerAt } from './modelChoice'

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

describe('lastAnswerAt', () => {
  const question = { role: 'user', createdAt: '2026-11-11T10:05:00Z' }
  const answer = { role: 'assistant', createdAt: '2026-11-11T10:00:00Z' }

  it('is the last answer, never a question that came after it or stands alone', () => {
    expect(lastAnswerAt([answer, question], '2026-11-11T10:05:00Z')).toBe(answer.createdAt)
    expect(lastAnswerAt([question], '2026-11-11T10:05:00Z')).toBeUndefined()
  })

  it('falls back to the newest message of a conversation longer than one history page', () => {
    const page = Array.from({ length: HISTORY_PAGE_LIMIT }, () => answer)
    expect(lastAnswerAt(page, '2026-11-11T12:00:00Z')).toBe('2026-11-11T12:00:00Z')
  })
})
