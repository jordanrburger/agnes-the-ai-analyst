import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { JourneySample } from './api'
import { createJourneys } from './journeys'

const settle = () => vi.advanceTimersByTime(100)
const idleFlush = () => vi.advanceTimersByTime(16_000)

const hide = (hidden: boolean) =>
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden })

describe('chat journeys', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    hide(false)
  })

  afterEach(() => {
    vi.useRealTimers()
    hide(false)
  })

  it('posts one sample with only the contract keys for a journey that ended', () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(204)
    const journeys = createJourneys(post, true)
    journeys.start('chat_open')
    journeys.mark('chat_open')
    journeys.end('chat_open')
    settle()
    idleFlush()
    expect(post).toHaveBeenCalledTimes(1)
    const [samples] = post.mock.calls[0] ?? []
    expect(samples).toHaveLength(1)
    expect(Object.keys(samples?.[0] ?? {}).sort()).toEqual([
      'duration_ms',
      'journey',
      'layout_shift',
      'long_task_ms',
      'long_tasks',
    ])
    expect(samples?.[0]?.journey).toBe('chat_open')
    expect(post.mock.calls[0]?.[1]).toBe(false)
  })

  it('sends the samples left when the page goes away with keepalive', () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(204)
    const journeys = createJourneys(post, true)
    journeys.start('chat_open')
    journeys.end('chat_open')
    settle()
    journeys.abandon()
    expect(post).toHaveBeenCalledTimes(1)
    expect(post.mock.calls[0]?.[1]).toBe(true)
  })

  it('drops a journey the reader abandoned', () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(204)
    const journeys = createJourneys(post, true)
    journeys.start('chat_new')
    journeys.abandon()
    journeys.end('chat_new')
    settle()
    idleFlush()
    expect(post).not.toHaveBeenCalled()
    expect(journeys.has('chat_new')).toBe(false)
  })

  it('never times a journey that starts while the tab is hidden', () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(204)
    const journeys = createJourneys(post, true)
    hide(true)
    journeys.start('chat_load')
    hide(false)
    journeys.end('chat_load')
    settle()
    idleFlush()
    expect(post).not.toHaveBeenCalled()
  })

  it('posts nothing while the flag is off', () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(204)
    const journeys = createJourneys(post, false)
    journeys.start('chat_first_token')
    journeys.mark('chat_first_token')
    journeys.end('chat_first_token')
    settle()
    idleFlush()
    journeys.flush()
    expect(post).not.toHaveBeenCalled()
  })

  it('stops sending once the endpoint answers 404', async () => {
    const post = vi
      .fn<(samples: JourneySample[], keepalive: boolean) => Promise<number>>()
      .mockResolvedValue(404)
    const journeys = createJourneys(post, true)
    journeys.start('chat_open')
    journeys.end('chat_open')
    settle()
    idleFlush()
    await vi.advanceTimersByTimeAsync(0)
    journeys.start('chat_open')
    journeys.end('chat_open')
    settle()
    idleFlush()
    expect(post).toHaveBeenCalledTimes(1)
  })
})
