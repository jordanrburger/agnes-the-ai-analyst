import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { LIVE, LiveData, connectHref, contactHref, type DataStatus } from './liveData'

function status(over: Partial<DataStatus> = {}): DataStatus {
  return {
    mode: 'viewer',
    version: 2,
    reader: 'self',
    frame: { state: 'connected' },
    can_refresh: true,
    has_fetches: false,
    incomplete: false,
    stale: false,
    truncated: false,
    refusals: [],
    missing_columns: [],
    as_of_due: false,
    refreshed_at: '2026-11-13T10:00:00Z',
    last_attempt: { at: '2026-11-13T10:00:00Z', outcome: 'succeeded' },
    refresh: { state: 'idle' },
    ...over,
  }
}

let now = 0

function setup(read: () => Promise<DataStatus>, progress = vi.fn()) {
  const readStatus = vi.fn(read)
  const post = vi.fn()
  const live = new LiveData({
    readStatus,
    readProgress: progress.getMockImplementation()
      ? progress
      : vi.fn().mockResolvedValue({ state: 'idle', fetches: [] }),
    post,
    visible: () => true,
    now: () => now,
  })
  return { live, readStatus, post }
}

async function advance(ms: number) {
  now += ms
  await vi.advanceTimersByTimeAsync(ms)
}

beforeEach(() => {
  now = 1_000_000
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

describe('live-data status reads', () => {
  it('caps hint-driven reads however often the frame posts, and ignores unknown hints', async () => {
    const { live, readStatus } = setup(async () => status())
    await live.read()
    readStatus.mockClear()
    for (let i = 0; i < 300; i++) {
      live.hint('pub-data')
      live.hint('pub-anything')
      await advance(200)
    }
    expect(readStatus.mock.calls.length).toBeLessThanOrEqual(LIVE.hintReadsPerMinute)
    expect(readStatus.mock.calls.length).toBeGreaterThan(0)
  })

  it('lets a frame that loads during the first read reuse it instead of reading again', async () => {
    let answer: (s: DataStatus) => void = () => undefined
    const { live, readStatus } = setup(
      () => new Promise<DataStatus>((resolve) => (answer = resolve)),
    )
    void live.read()
    live.frameLoaded()
    answer(status())
    await advance(0)
    expect(readStatus).toHaveBeenCalledTimes(1)
    live.frameLoaded()
    expect(readStatus).toHaveBeenCalledTimes(2)
  })

  it('waits for the frame to load its data before the first read, or reads after a pause', async () => {
    const { live, readStatus } = setup(async () => status())
    live.start()
    live.frameLoaded()
    live.focus()
    await advance(LIVE.firstReadMs - 1)
    expect(readStatus).not.toHaveBeenCalled()
    live.hint('pub-data')
    expect(readStatus).toHaveBeenCalledTimes(1)
    await advance(LIVE.firstReadMs)
    expect(readStatus).toHaveBeenCalledTimes(1)
    live.dispose()
    const silent = setup(async () => status())
    silent.live.start()
    await advance(LIVE.firstReadMs)
    expect(silent.readStatus).toHaveBeenCalledTimes(1)
    silent.live.dispose()
  })

  it('keeps one read in flight and backs off after 429', async () => {
    let answer: (s: DataStatus) => void = () => undefined
    const { live, readStatus } = setup(
      () => new Promise<DataStatus>((resolve) => (answer = resolve)),
    )
    void live.read()
    void live.read()
    void live.read()
    expect(readStatus).toHaveBeenCalledTimes(1)
    answer(status())
    await advance(0)
    expect(readStatus).toHaveBeenCalledTimes(2)
    answer(status())
    await advance(0)
    readStatus.mockImplementation(async () => {
      throw new ApiError('slow down', 429)
    })
    await live.read()
    readStatus.mockClear()
    await live.read()
    expect(readStatus).not.toHaveBeenCalled()
    await advance(LIVE.backoffMs)
    expect(readStatus).toHaveBeenCalledTimes(1)
  })

  it('clears what it showed when the session ends or the read fails', async () => {
    const { live, readStatus } = setup(async () => status({ refusals: [{ kind: 'forbidden' }] }))
    await live.read()
    expect(live.state.status?.refusals).toHaveLength(1)
    readStatus.mockImplementation(async () => {
      throw new ApiError('signed out', 401)
    })
    await live.read()
    expect(live.state).toMatchObject({ status: null, failure: 'signed_out' })
    readStatus.mockImplementation(async () => status())
    await live.read()
    readStatus.mockImplementation(async () => {
      throw new Error('offline')
    })
    await live.read()
    expect(live.state).toMatchObject({ status: null, failure: 'unavailable' })
  })

  it('stops reading after 404 and drops a late answer once disposed', async () => {
    let answer: (s: DataStatus) => void = () => undefined
    const { live, readStatus } = setup(
      () => new Promise<DataStatus>((resolve) => (answer = resolve)),
    )
    void live.read()
    live.dispose()
    answer(status({ refusals: [{ kind: 'forbidden' }] }))
    await advance(0)
    expect(live.state.status).toBeNull()
    const gone = setup(async () => {
      throw new ApiError('off', 404)
    })
    await gone.live.read()
    gone.readStatus.mockClear()
    gone.live.hint('pub-data')
    await advance(LIVE.hintDebounceMs)
    await gone.live.read()
    expect(gone.readStatus).not.toHaveBeenCalled()
    expect(readStatus).toHaveBeenCalledTimes(1)
  })

  it('asks an honest document to re-read when shared data was refreshed elsewhere', async () => {
    const { live, readStatus, post } = setup(async () => status({ mode: 'shared' }))
    await live.read()
    readStatus.mockImplementation(async () =>
      status({ mode: 'shared', refreshed_at: '2026-11-13T10:05:00Z' }),
    )
    await live.read()
    expect(post).toHaveBeenCalledWith({ type: 'pub-data-sync' })
  })
})

describe('progress polling', () => {
  it('runs to a deadline a forged hint cannot extend, then cools down', async () => {
    const progress = vi.fn().mockResolvedValue({ state: 'running', fetches: [] })
    const { live } = setup(async () => status({ has_fetches: true }), progress)
    await live.read()
    live.hint('pub-data-progress')
    for (let t = 0; t < LIVE.progressHintMs; t += 10_000) {
      live.hint('pub-data-progress')
      await advance(10_000)
    }
    await advance(2_000)
    const calls = progress.mock.calls.length
    expect(calls).toBeLessThanOrEqual(LIVE.progressHintMs / LIVE.progressEveryMs + 1)
    live.hint('pub-data-progress')
    await advance(10_000)
    expect(progress.mock.calls.length).toBe(calls)
  })

  it('stops after two idle answers and never polls without fetches', async () => {
    const progress = vi.fn().mockResolvedValue({ state: 'idle', fetches: [] })
    const none = setup(async () => status({ has_fetches: false }), progress)
    await none.live.read()
    none.live.hint('pub-data-progress')
    await advance(5_000)
    expect(progress).not.toHaveBeenCalled()
    const some = setup(async () => status({ has_fetches: true }), progress)
    await some.live.read()
    some.live.hint('pub-data-progress')
    await advance(10_000)
    expect(progress).toHaveBeenCalledTimes(2)
  })
})

describe('refresh', () => {
  it('posts the refresh only after a fresh status allows it, else says when the next one may run', async () => {
    const { live, post } = setup(async () =>
      status({ can_refresh: false, next_allowed_at: '2026-11-13T11:00:00Z' }),
    )
    await live.refresh()
    expect(post).not.toHaveBeenCalledWith({ type: 'pub-data-refresh' })
    expect(live.state).toMatchObject({ refresh: 'cadence', cadenceUntil: '2026-11-13T11:00:00Z' })
  })

  it('completes only when the server records a new attempt', async () => {
    const { live, readStatus, post } = setup(async () => status())
    await live.refresh()
    expect(post).toHaveBeenCalledWith({ type: 'pub-data-refresh' })
    readStatus.mockImplementation(async () => status({ refresh: { state: 'running' } }))
    await advance(LIVE.refreshEveryMs)
    expect(live.state.refresh).toBe('running')
    readStatus.mockImplementation(async () =>
      status({ last_attempt: { at: '2026-11-13T10:09:00Z', outcome: 'failed' } }),
    )
    await advance(LIVE.refreshEveryMs)
    expect(live.state.refresh).toBe('failed')
  })

  it('says the refresh did not start when nothing changed and nothing runs', async () => {
    const { live } = setup(async () => status())
    await live.refresh()
    await advance(LIVE.refreshStartMs + LIVE.refreshEveryMs)
    expect(live.state.refresh).toBe('not_started')
  })

  it('waits for confirmation without advising a reload when the work cannot be observed', async () => {
    const { live } = setup(async () => status({ refresh: { state: 'unobservable' } }))
    await live.refresh()
    await advance(LIVE.refreshStartMs + LIVE.refreshEveryMs)
    expect(live.state.refresh).toBe('confirming')
    await advance(LIVE.refreshDeadlineMs)
    expect(live.state.refresh).toBe('unconfirmed')
  })
})

describe('links built by the shell', () => {
  it('builds Connect only from a valid source id and Contact only from a plain address', () => {
    expect(connectHref('keboola.stack:1')).toBe('/settings/connections?source=keboola.stack%3A1')
    expect(connectHref('https://evil.example.com')).toBeNull()
    expect(connectHref('a b')).toBeNull()
    expect(contactHref('dana@example.com')).toBe('mailto:dana@example.com')
    expect(contactHref('dana@example.com?subject=x')).toBeNull()
    expect(contactHref('javascript:alert(1)')).toBeNull()
  })
})
