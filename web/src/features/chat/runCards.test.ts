import { describe, expect, it } from 'vitest'
import type { TranscriptItem } from './model'
import { END, groupRuns, placeRuns, type RunRow } from './runCards'
import { TASK_WAITING_END } from '../../patterns/statusWords'

const run = (id: string, over: Partial<RunRow> = {}): RunRow => ({
  run_id: id,
  status: 'succeeded',
  live: false,
  run_now: false,
  files: [],
  can_cancel: false,
  cancel_requested: false,
  report_kind: 'none',
  schedule_id: 's1',
  moment: `2026-10-0${id}T09:00:00Z`,
  ...over,
})

const message = (id: string, createdAt: string): TranscriptItem => ({
  kind: 'message',
  message: { id, role: 'user', parts: [], createdAt },
})

describe('groupRuns', () => {
  it('keeps the projected result until its canonical message is loaded and removes only that run from a group', () => {
    const runs = [run('1'), run('2'), run('3', { live: true, status: 'running' })]
    const progress: TranscriptItem = {
      kind: 'message',
      message: {
        id: 'progress',
        role: 'assistant',
        clientMsgId: 'agent_post:run:2:progress',
        parts: [{ type: 'text', text: 'Working' }],
      },
    }
    expect(groupRuns(runs, [progress]).map((entry) => entry.runIds)).toEqual([['1', '2'], ['3']])
    const result: TranscriptItem = {
      kind: 'message',
      message: {
        ...progress.message,
        id: 'canonical-result',
        persistedId: 'canonical-result',
        producerRunId: '2',
        parts: [{ type: 'text', text: '400 USD' }],
      },
    }
    expect(groupRuns(runs, [progress, result]).map((entry) => entry.runIds)).toEqual([['1'], ['3']])
    expect(groupRuns(runs, [progress]).map((entry) => entry.runIds)).toEqual([['1', '2'], ['3']])
  })

  it('folds consecutive quiet runs and same-error failures, and ends with live runs', () => {
    const failure = { status: 'failed', error: { code: 'x', text: 'Boom' } }
    const entries = groupRuns([
      run('1'),
      run('2'),
      run('3', failure),
      run('4', failure),
      run('5', { live: true, status: 'running' }),
    ])
    expect(entries.map((e) => [e.type, e.runIds])).toEqual([
      ['quiet', ['1', '2']],
      ['failed', ['3', '4']],
      ['live', ['5']],
    ])
  })

  it('classifies stopped, fixed, finished and waiting runs', () => {
    const entries = groupRuns([
      run('1', { status: 'cancelled' }),
      run('2', { status: 'failed', superseded_by_run_id: '3' }),
      run('3', { report_kind: null }),
      run('4', { end_reason: 'task_waiting' }),
    ])
    expect(entries.map((e) => e.type)).toEqual(['stopped', 'fixed', 'finished', 'waiting'])
  })
})

describe('placeRuns', () => {
  it('puts a card before the first message that is newer and the rest at the end', () => {
    const items = [message('a', '2026-10-02T00:00:00Z'), message('b', '2026-10-05T00:00:00Z')]
    const entries = groupRuns([
      run('1', { report_kind: 'findings' }),
      run('3', { report_kind: 'findings' }),
      run('9', { report_kind: 'findings' }),
    ])
    const placed = placeRuns(entries, items)
    expect(placed.get(0)?.map((e) => e.key)).toEqual(['1'])
    expect(placed.get(1)?.map((e) => e.key)).toEqual(['3'])
    expect(placed.get(END)?.map((e) => e.key)).toEqual(['9'])
  })

  it('keeps a run still waiting on a handoff last, with only work running now after it', () => {
    const items = [message('a', '2026-10-02T00:00:00Z'), message('b', '2026-10-05T00:00:00Z')]
    const entries = groupRuns([
      run('3', { end_reason: TASK_WAITING_END }),
      run('4', { live: true, status: 'running' }),
      run('6'),
      run('7'),
    ])
    const placed = placeRuns(entries, items)
    expect(placed.get(1)).toBeUndefined()
    expect(placed.get(END)?.map((e) => e.type)).toEqual(['quiet', 'waiting', 'live'])
  })
})
