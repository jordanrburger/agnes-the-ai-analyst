import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import type { TurnStatus } from './api'
import { createTurnWatcher, type TurnWatcherDeps } from './turnWatcher'

const turn = (state: string): NonNullable<TurnStatus['turns']>[number] => ({
  turn_id: 't1',
  state,
  exec_state: 'delivered',
  evidence: '',
  seq: 1,
})

const setup = (statuses: (TurnStatus | Error)[], overrides: Partial<TurnWatcherDeps> = {}) => {
  const fetchStatus = vi.fn(async () => {
    const next = statuses.shift()
    if (!next || next instanceof Error) throw next ?? new Error('none')
    return next
  })
  const deps: TurnWatcherDeps = {
    fetchStatus,
    isHidden: () => false,
    socketLive: () => false,
    currentChatId: () => 'c1',
    submitPending: () => false,
    renderedAssistantId: () => null,
    reconcile: vi.fn(async () => true),
    onState: vi.fn(),
    onRefused: vi.fn(),
    onTurnOutcome: vi.fn(),
    onStopTurns: vi.fn(),
    ...overrides,
  }
  return { watcher: createTurnWatcher(deps), deps, fetchStatus }
}

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('turn status watcher', () => {
  it('polls a running turn until it ends and reports its outcome', async () => {
    const t = setup([{ state: 'idle', turns: [turn('not_answered')] }])
    t.watcher.observe('c1', { state: 'running', turns: [turn('running')] })
    await vi.advanceTimersByTimeAsync(3000)
    expect(t.fetchStatus).toHaveBeenCalledWith('c1', ['t1'])
    expect(t.deps.onTurnOutcome).toHaveBeenCalledWith(
      expect.objectContaining({ state: 'not_answered' }),
      'c1',
    )
    expect(t.watcher.isActive()).toBe(false)
  })

  it('stops polling and hands back a refusal', async () => {
    const t = setup([new ApiError('403 Forbidden', 403)])
    t.watcher.observe('c1', { state: 'possibly_running' })
    await vi.advanceTimersByTimeAsync(3000)
    expect(t.deps.onRefused).toHaveBeenCalled()
    expect(t.watcher.isActive()).toBe(false)
  })

  it('waits while the tab is hidden and resumes when it is shown', async () => {
    let hidden = true
    const t = setup([{ state: 'idle' }], { isHidden: () => hidden })
    t.watcher.observe('c1', { state: 'uncertain' })
    await vi.advanceTimersByTimeAsync(20_000)
    expect(t.fetchStatus).not.toHaveBeenCalled()
    hidden = false
    t.watcher.visibilityChanged()
    await vi.advanceTimersByTimeAsync(0)
    expect(t.fetchStatus).toHaveBeenCalledTimes(1)
  })
})
