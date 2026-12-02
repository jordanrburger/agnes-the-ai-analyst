import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { Draft } from './api'
import { Autosaver, digest, newestFitting } from './autosave'

const draft = { markdown: 'text', title: 'Title', mode: 'document' as const }

function make(suspended: { value: boolean }, saved: { value: number }) {
  const save = vi.fn(async () => ({ revision: ++saved.value }))
  const saver = new Autosaver({
    read: () => draft,
    save,
    revision: 1,
    acknowledged: digest({ ...draft, markdown: 'older' }),
    onStatus: () => undefined,
    onAcknowledged: () => undefined,
    suspended: () => suspended.value,
    debounceMs: 10,
    retryMs: 10,
  })
  return { saver, save }
}

describe('autosave while the page is read-only', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('writes nothing on a touch, a flush or a timer, and keeps the change dirty', async () => {
    const suspended = { value: true }
    const { saver, save } = make(suspended, { value: 1 })
    saver.touch()
    await vi.advanceTimersByTimeAsync(100)
    expect(await saver.flush()).toBe('failed')
    expect(save).not.toHaveBeenCalled()
  })

  it('saves the kept change once the lock is gone and the saver resumes', async () => {
    const suspended = { value: true }
    const { saver, save } = make(suspended, { value: 1 })
    saver.touch()
    suspended.value = false
    saver.resume()
    await vi.advanceTimersByTimeAsync(100)
    expect(save).toHaveBeenCalledTimes(1)
  })

  it('reports a save acknowledged while suspended as saved and clears the Saving status', async () => {
    vi.useRealTimers()
    const suspended = { value: false }
    const statuses: string[] = []
    let release: () => void = () => undefined
    const save = vi.fn(
      () =>
        new Promise<{ revision: number }>((resolve) => {
          release = () => resolve({ revision: 2 })
        }),
    )
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => statuses.push(status.state),
      onAcknowledged: () => undefined,
      suspended: () => suspended.value,
    })
    const flushed = saver.flush()
    suspended.value = true
    release()
    expect(await flushed).toBe('saved')
    suspended.value = false
    saver.resume()
    expect(statuses.at(-1)).toBe('saved')
  })
})

describe('autosave while the document is being published', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('keeps the text, shows it unsaved and retries until the save goes through', async () => {
    let busy = true
    const save = vi.fn(async () => {
      if (busy) throw new ApiError('busy', 409, [], { error: 'document_publishing' })
      return { revision: 2 }
    })
    const states: string[] = []
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => states.push(status.state),
      onAcknowledged: () => undefined,
      debounceMs: 10,
      retryMs: 10,
    })
    saver.touch()
    await vi.advanceTimersByTimeAsync(15)
    expect(save).toHaveBeenCalledTimes(1)
    expect(states.at(-1)).toBe('unsaved')
    busy = false
    await vi.advanceTimersByTimeAsync(15)
    expect(save).toHaveBeenCalledTimes(2)
    expect(states.at(-1)).toBe('saved')
    saver.dispose()
  })
})

describe('autosave backs off while the document is being published', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('waits longer after each refusal, says why, and stops when disposed', async () => {
    const save = vi.fn(async () => {
      throw new ApiError('busy', 409, [], { error: 'document_publishing' })
    })
    const messages: (string | undefined)[] = []
    const saver = new Autosaver({
      read: () => draft,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => messages.push(status.message),
      onAcknowledged: () => undefined,
      debounceMs: 10,
      retryMs: 100,
    })
    saver.touch()
    await vi.advanceTimersByTimeAsync(10)
    expect(save).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(100)
    expect(save).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(100)
    expect(save).toHaveBeenCalledTimes(2)
    await vi.advanceTimersByTimeAsync(100)
    expect(save).toHaveBeenCalledTimes(3)
    expect(messages.some((message) => Boolean(message))).toBe(true)
    saver.dispose()
    await vi.advanceTimersByTimeAsync(5000)
    expect(save).toHaveBeenCalledTimes(3)
  })
})

describe('autosave when the newest change cannot be written', () => {
  it('saves the last text that can be written and keeps reporting the failure', async () => {
    const current = { ...draft, markdown: 'text **!**' }
    const kept = { ...draft, markdown: 'text' }
    const statuses: Array<{ state: string; message?: string }> = []
    const acknowledged: string[] = []
    const save = vi.fn(async (_draft: Draft) => ({ revision: 2 }))
    const saver = new Autosaver({
      read: () => current,
      save,
      revision: 1,
      acknowledged: digest({ ...draft, markdown: 'older' }),
      onStatus: (status) => statuses.push(status),
      onAcknowledged: (written) => acknowledged.push(written.markdown),
      validate: (written) => (written.markdown === current.markdown ? 'cannot write it' : null),
      salvage: () => kept,
    })
    expect(await saver.flush()).toBe('failed')
    expect(save).toHaveBeenCalledTimes(1)
    expect(save.mock.calls[0]?.[0]).toEqual(kept)
    expect(acknowledged).toEqual(['text'])
    expect(statuses.at(-1)).toEqual({ state: 'failed', message: 'cannot write it' })
    expect(await saver.flush()).toBe('failed')
    expect(save).toHaveBeenCalledTimes(1)
  })
})

describe('finding the newest text that can be saved', () => {
  const fits = (item: string) => (item.startsWith('ok') ? item.toUpperCase() : null)

  it('keeps a newer saveable step after an earlier unsaveable one', () => {
    expect(newestFitting(['ok-1', 'bad-2', 'ok-3', 'bad-4'], fits)).toEqual({
      index: 2,
      value: 'OK-3',
    })
  })

  it('checks a bounded number of recent steps, then the last saved one', () => {
    const trail = ['ok-0', ...Array.from({ length: 30 }, (_, i) => `bad-${i}`)]
    const checked: string[] = []
    const found = newestFitting(trail, (item) => {
      checked.push(item)
      return fits(item)
    })
    expect(found).toEqual({ index: 0, value: 'OK-0' })
    expect(checked).toHaveLength(21)
  })

  it('finds nothing when no step can be saved', () => {
    expect(newestFitting(['bad-1', 'bad-2'], fits)).toBeNull()
  })
})
