import { QueryObserver } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './errors'
import { createQueryClient, reloadQueriesWhenServerIsBack } from './queryClient'

const RESTARTING = { error: 'server_upgrading', detail: 'Agnes is upgrading.', retry_after: 15 }

const restartAnswer = () => new ApiError('503', 503, [], undefined, RESTARTING)

const versionAnswers = (...statuses: number[]) => {
  const probe = vi.fn(async () => new Response('{}', { status: statuses.shift() ?? 200 }))
  vi.stubGlobal('fetch', probe)
  return probe
}

const panel = (queryFn: () => Promise<string>, meta?: Record<string, unknown>) => {
  const client = createQueryClient()
  const stop = reloadQueriesWhenServerIsBack(client)
  const observer = new QueryObserver(client, { queryKey: ['panel'], queryFn, retry: false, meta })
  const unsubscribe = observer.subscribe(() => undefined)
  return {
    observer,
    done: async () => {
      unsubscribe()
      stop()
      await vi.advanceTimersByTimeAsync(10_000)
      const probes = vi.mocked(fetch).mock.calls.length
      await vi.advanceTimersByTimeAsync(30_000)
      expect(vi.mocked(fetch).mock.calls.length).toBe(probes)
    },
  }
}

describe('a panel that failed to load while the server restarted', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it('loads again by itself, and only after the server answers', async () => {
    const probe = versionAnswers(503, 200)
    const queryFn = vi.fn<() => Promise<string>>().mockRejectedValueOnce(restartAnswer())
    queryFn.mockResolvedValue('files')
    const { observer, done } = panel(queryFn)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(probe).toHaveBeenCalledTimes(1)
    expect(queryFn).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(probe).toHaveBeenCalledTimes(2)
    expect(observer.getCurrentResult().data).toBe('files')
    await done()
  })

  it('slows down when the server answers but the panel still fails', async () => {
    versionAnswers()
    const queryFn = vi
      .fn<() => Promise<string>>()
      .mockImplementation(() => Promise.reject(restartAnswer()))
    const { done } = panel(queryFn)
    await vi.advanceTimersByTimeAsync(7_000)
    expect(queryFn).toHaveBeenCalledTimes(4)
    await vi.advanceTimersByTimeAsync(7_000)
    expect(queryFn).toHaveBeenCalledTimes(4)
    await done()
  })

  it('leaves a panel that opted out alone: no probe, no refetch', async () => {
    const probe = versionAnswers()
    const queryFn = vi
      .fn<() => Promise<string>>()
      .mockImplementation(() => Promise.reject(restartAnswer()))
    const { observer, done } = panel(queryFn, { recoverWhenServerIsBack: false })
    await vi.advanceTimersByTimeAsync(30_000)
    expect(probe).not.toHaveBeenCalled()
    expect(queryFn).toHaveBeenCalledTimes(1)
    expect(observer.getCurrentResult().status).toBe('error')
    await done()
  })
})
