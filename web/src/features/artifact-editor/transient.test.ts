import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { Autosaver, digest, type SaveStatus } from './autosave'
import { isTransient, readableError, retryAfterSeconds, UPDATING_RETRY } from './api'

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
    await vi.advanceTimersByTimeAsync(14_999)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(save).toHaveBeenCalledTimes(2)
    saver.dispose()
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
    expect(readableError(upgrading(), 'Could not publish')).toBe(UPDATING_RETRY)
    expect(readableError(new ApiError('x', 503), 'Could not publish')).toBe(UPDATING_RETRY)
    expect(readableError(new ApiError('x', 500), 'Could not publish')).toContain('500')
  })
})
