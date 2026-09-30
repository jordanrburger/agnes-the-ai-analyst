import { afterEach, describe, expect, it, vi } from 'vitest'
import { followRun, loadScheduleRuns, runOutcomeMessage } from './runs'
import type { AgentRun, ScheduleRow } from './types'

const run = (id: string, status: string): AgentRun =>
  ({ id, agent_id: 'a1', status, asks_owner: false, needs_attention: false }) as AgentRun

const schedule = (overrides: Partial<ScheduleRow>): ScheduleRow =>
  ({ id: 's1', agent_slug: 'ada', attention_run_ids: [], ...overrides }) as ScheduleRow

afterEach(() => vi.useRealTimers())

describe('loadScheduleRuns', () => {
  it('fetches attention runs the recent page does not include', async () => {
    const client = {
      listRuns: vi.fn().mockResolvedValue({ data: [run('r1', 'failed')], has_more: false }),
      getRun: vi.fn().mockResolvedValue(run('r0', 'needs_input')),
    }
    const history = await loadScheduleRuns(client, schedule({ attention_run_ids: ['r1', 'r0'] }))
    expect(client.getRun).toHaveBeenCalledTimes(1)
    expect(client.getRun).toHaveBeenCalledWith('ada', 'r0')
    expect(history.older.map((r) => r.id)).toEqual(['r0'])
    expect(history.recent.map((r) => r.id)).toEqual(['r1'])
  })
})

describe('followRun', () => {
  it('polls until the run reaches a terminal status', async () => {
    vi.useFakeTimers()
    const fetchRun = vi
      .fn()
      .mockResolvedValueOnce(run('r1', 'running'))
      .mockResolvedValueOnce(run('r1', 'failed'))
    const done = followRun(fetchRun, {
      firstDelayMs: 2000,
      delayMs: 3000,
      maxTries: 5,
      isCancelled: () => false,
    })
    await vi.advanceTimersByTimeAsync(2000)
    expect(fetchRun).toHaveBeenCalledTimes(1)
    await vi.advanceTimersByTimeAsync(3000)
    await expect(done).resolves.toMatchObject({ status: 'failed' })
    expect(fetchRun).toHaveBeenCalledTimes(2)
  })

  it('stops without fetching once cancelled', async () => {
    vi.useFakeTimers()
    const fetchRun = vi.fn()
    const done = followRun(fetchRun, {
      firstDelayMs: 10,
      delayMs: 10,
      maxTries: 5,
      isCancelled: () => true,
    })
    await vi.advanceTimersByTimeAsync(10)
    await expect(done).resolves.toBeNull()
    expect(fetchRun).not.toHaveBeenCalled()
  })
})

describe('runOutcomeMessage', () => {
  it('reports success and failure with the error message', () => {
    expect(runOutcomeMessage('Digest', { status: 'succeeded' })).toEqual({
      text: 'Digest succeeded.',
      kind: 'success',
    })
    expect(runOutcomeMessage('Digest', { status: 'failed', error_message: 'timeout' })).toEqual({
      text: 'Digest failed: timeout',
      kind: 'error',
    })
  })
})
