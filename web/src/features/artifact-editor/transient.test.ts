import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { Autosaver, digest, type SaveStatus } from './autosave'
import { isTransient, readableError, retryAfterSeconds } from './api'

const draft = { markdown: 'text', title: 'Title', mode: 'document' as const }

const upgrading = (retryAfter?: number) =>
  new ApiError('Agnes is upgrading', 503, [], 'Agnes is upgrading or restarting.', {
    error: 'server_upgrading',
    detail: 'Agnes is upgrading or restarting.',
    ...(retryAfter === undefined ? {} : { retry_after: retryAfter }),
  })

function make(failures: ApiError[]) {
  let revision = 1
  const save = vi.fn(async () => {
    const next = failures.shift()
    if (next) throw next
    revision += 1
    return { revision }
  })
  const states: SaveStatus[] = []
  const recovered = vi.fn()
  const saver = new Autosaver({
    read: () => draft,
    save,
    revision: 1,
    acknowledged: digest({ ...draft, markdown: 'older' }),
    onStatus: (status) => states.push(status),
    onAcknowledged: () => undefined,
    onRecovered: recovered,
    debounceMs: 10,
  })
  return { saver, save, states, recovered }
}

describe('saving while the server is updating', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('waits for the time the server names, keeps the text and saves once it answers', async () => {
    const { saver, save, states, recovered } = make([upgrading(15)])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(save).toHaveBeenCalledTimes(1)
    expect(states.at(-1)?.state).toBe('unsaved')
    expect(states.at(-1)?.message).toBeTruthy()
    expect(states.some((status) => status.state === 'failed')).toBe(false)
    await vi.advanceTimersByTimeAsync(14_000)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(save).toHaveBeenCalledTimes(2)
    expect(states.at(-1)?.state).toBe('saved')
    expect(recovered).toHaveBeenCalledTimes(1)
    saver.dispose()
  })

  it('treats a bare 502 from the proxy the same way, waiting the default time', async () => {
    const { saver, save, states } = make([new ApiError('HTTP 502', 502)])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(states.at(-1)?.state).toBe('unsaved')
    expect(states.at(-1)?.message).toBeTruthy()
    await vi.advanceTimersByTimeAsync(14_999)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(save).toHaveBeenCalledTimes(2)
    saver.dispose()
  })

  it('tells an update from an unreachable server', async () => {
    const update = make([upgrading(15)])
    update.saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    const outage = make([new ApiError('HTTP 503', 503)])
    outage.saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(update.states.at(-1)?.message).toBeTruthy()
    expect(outage.states.at(-1)?.message).toBeTruthy()
    expect(update.states.at(-1)?.message).not.toBe(outage.states.at(-1)?.message)
    update.saver.dispose()
    outage.saver.dispose()
  })

  it('keeps trying while the server keeps saying it is updating, and stops when disposed', async () => {
    const { saver, save } = make([upgrading(1), upgrading(1), upgrading(1)])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(save).toHaveBeenCalledTimes(3)
    saver.dispose()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(save).toHaveBeenCalledTimes(3)
  })

  it('caps a long wait at a minute', async () => {
    const { saver, save } = make([upgrading(900)])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    await vi.advanceTimersByTimeAsync(59_000)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(save).toHaveBeenCalledTimes(2)
    saver.dispose()
  })

  it('still reports an ordinary client error as a failed save without retrying', async () => {
    const { saver, save, states } = make([new ApiError('bad', 400, [], { error: 'invalid' })])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(states.at(-1)?.state).toBe('failed')
    await vi.advanceTimersByTimeAsync(120_000)
    expect(save).toHaveBeenCalledTimes(1)
    saver.dispose()
  })
})

describe('one pending timer while saving is interrupted', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('does not save early when the person types during the wait', async () => {
    const { saver, save } = make([upgrading(15)])
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(5_000)
    saver.touch()
    expect(vi.getTimerCount()).toBe(1)
    await vi.advanceTimersByTimeAsync(5_000)
    saver.touch()
    await vi.advanceTimersByTimeAsync(4_000)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1_000)
    expect(save).toHaveBeenCalledTimes(2)
    saver.dispose()
  })

  it('leaves no stray timer when typing during a save that then fails', async () => {
    let fail: (error: unknown) => void = () => undefined
    const save = vi.fn(
      () =>
        new Promise<{ revision: number }>((_, reject) => {
          fail = reject
        }),
    )
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: () => undefined,
      onAcknowledged: () => undefined,
      debounceMs: 10,
    })
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    saver.touch()
    fail(upgrading(15))
    await vi.advanceTimersByTimeAsync(0)
    expect(vi.getTimerCount()).toBe(1)
    saver.dispose()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('does not save again after a conflict even if a wait was pending', async () => {
    const states: string[] = []
    const save = vi
      .fn()
      .mockRejectedValueOnce(new ApiError('busy', 409, [], { error: 'document_publishing' }))
      .mockRejectedValueOnce(
        new ApiError('stale', 409, [], { error: 'stale_revision', current_revision: 9 }),
      )
      .mockResolvedValue({ revision: 10 })
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => states.push(status.state),
      onAcknowledged: () => undefined,
      debounceMs: 10,
      retryMs: 100,
    })
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    await vi.advanceTimersByTimeAsync(100)
    expect(save).toHaveBeenCalledTimes(2)
    expect(states.at(-1)).toBe('conflict')
    expect(vi.getTimerCount()).toBe(0)
    await vi.advanceTimersByTimeAsync(300_000)
    expect(save).toHaveBeenCalledTimes(2)
    expect(states.at(-1)).toBe('conflict')
    saver.dispose()
  })
})

describe('a long outage', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('warns after about two minutes of unreachable answers and keeps retrying', async () => {
    const { saver, save, states } = make(
      Array.from({ length: 40 }, () => new ApiError('HTTP 503', 503)),
    )
    saver.touch()
    await vi.advanceTimersByTimeAsync(60_000)
    const early = states.at(-1)
    expect(early?.state).toBe('unsaved')
    await vi.advanceTimersByTimeAsync(80_000)
    const late = states.at(-1)
    expect(late?.state).toBe('offline')
    expect(late?.message).toBeTruthy()
    expect(late?.message).not.toBe(early?.message)
    const calls = save.mock.calls.length
    await vi.advanceTimersByTimeAsync(30_000)
    expect(save.mock.calls.length).toBeGreaterThan(calls)
    saver.dispose()
  })

  it('warns the same way when the connection itself keeps failing', async () => {
    let revision = 1
    const failures = Array.from({ length: 80 }, () => new TypeError('network'))
    const save = vi.fn(async () => {
      const next = failures.shift()
      if (next) throw next
      revision += 1
      return { revision }
    })
    const states: SaveStatus[] = []
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => states.push(status),
      onAcknowledged: () => undefined,
      debounceMs: 10,
    })
    saver.touch()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(states.at(-1)?.state).toBe('offline')
    expect(states.at(-1)?.message).toBeUndefined()
    await vi.advanceTimersByTimeAsync(80_000)
    expect(states.at(-1)?.state).toBe('offline')
    expect(states.at(-1)?.message).toBeTruthy()
    saver.dispose()
  })
})

describe('recognising an update in progress', () => {
  it('knows the upgrade statuses and the named error, and nothing else', () => {
    expect(isTransient(upgrading())).toBe(true)
    expect(isTransient(new ApiError('x', 502))).toBe(true)
    expect(isTransient(new ApiError('x', 504))).toBe(true)
    expect(isTransient(new ApiError('x', 500))).toBe(false)
    expect(isTransient(new ApiError('x', 409, [], { error: 'stale_revision' }))).toBe(false)
    expect(isTransient(new TypeError('network'))).toBe(false)
  })

  it('reads the wait from the body with a default and a cap', () => {
    expect(retryAfterSeconds(upgrading(20))).toBe(20)
    expect(retryAfterSeconds(upgrading())).toBe(15)
    expect(retryAfterSeconds(upgrading(500))).toBe(60)
    expect(retryAfterSeconds(new ApiError('x', 503))).toBe(15)
  })

  it('shows publish and assistant failures as the update message, not an HTTP code', () => {
    const update = readableError(upgrading(), 'Could not publish')
    const outage = readableError(new ApiError('x', 503), 'Could not publish')
    expect(update).not.toContain('503')
    expect(outage).not.toContain('503')
    expect(update).not.toBe(outage)
    expect(readableError(new ApiError('x', 500), 'Could not publish')).toContain('500')
  })
})
