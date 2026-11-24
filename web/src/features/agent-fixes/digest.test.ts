import { describe, expect, it } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import { bucketOf, buildDigest, dayStart, runHref, runTarget, type RecentRun } from './digest'

function run(over: Partial<RecentRun> = {}): RecentRun {
  return {
    id: 'run_1',
    agent_id: 'ag_1',
    trigger_kind: 'schedule',
    trigger_ref: 'sch_1',
    status: 'succeeded',
    needs_attention: false,
    usage: {},
    started_at: '2026-10-22T06:00:00Z',
    finished_at: '2026-10-22T06:02:00Z',
    ...over,
  } as RecentRun
}

const agents = [
  { id: 'ag_1', name: 'Pipeline watcher', slug: 'pipeline-watcher' },
] as AgentIndexRow[]

describe('bucketOf', () => {
  it('sorts every status into one of five buckets', () => {
    expect(bucketOf('succeeded')).toBe('finished')
    expect(bucketOf('succeeded', 'task_waiting')).toBe('held')
    expect(bucketOf('succeeded', 'task_waited')).toBeNull()
    expect(bucketOf('failed')).toBe('failed')
    expect(bucketOf('expired')).toBe('failed')
    expect(bucketOf('queued')).toBe('running')
    expect(bucketOf('needs_input')).toBe('waiting')
    expect(bucketOf('needs_attention')).toBe('waiting')
    expect(bucketOf('cancelled')).toBeNull()
  })
})

describe('buildDigest', () => {
  it('counts every run and keeps the newest line per schedule', () => {
    const digest = buildDigest(
      [
        run({ id: 'r3', status: 'running', started_at: '2026-10-22T09:00:00Z', finished_at: null }),
        run({
          id: 'r2',
          status: 'failed',
          error_message: 'Boom',
          started_at: '2026-10-22T08:00:00Z',
        }),
        run({ id: 'r1' }),
        run({ id: 'r0', trigger_ref: 'sch_2', status: 'cancelled' }),
      ],
      agents,
      [],
    )
    expect(digest.counts).toEqual({ waiting: 0, failed: 1, running: 1, held: 0, finished: 1 })
    expect(digest.lines.map((line) => line.key)).toEqual(['r3'])
    expect(digest.lines[0]).toMatchObject({ name: 'Pipeline watcher', detail: 'Running' })
  })

  it('counts a waiting run only until its task runs again', () => {
    const waiting = run({
      id: 'wait',
      trigger_ref: 'task_1',
      end_reason: 'task_waiting',
      started_at: '2026-10-22T08:00:00Z',
      finished_at: '2026-10-22T08:01:00Z',
    })
    expect(buildDigest([waiting], agents, []).counts.held).toBe(1)
    const resumed = run({
      id: 'done',
      trigger_ref: 'task_1',
      started_at: '2026-10-22T09:00:00Z',
      finished_at: '2026-10-22T09:05:00Z',
    })
    const digest = buildDigest([resumed, waiting], agents, [])
    expect(digest.counts.held).toBe(0)
    expect(digest.lines.map((line) => line.key)).toEqual(['done'])
  })

  it('puts what still asks for the owner first, with its fix', () => {
    const digest = buildDigest(
      [
        run({ id: 'ok', trigger_ref: 'sch_2', headline: 'Revenue up 4%' }),
        run({
          id: 'bad',
          status: 'failed',
          needs_attention: true,
          error_code: 'rate_limit',
          error_message: 'The model was busy',
          fix: { kind: 'retry', label: 'Try again', href: null },
          started_at: '2026-10-22T05:00:00Z',
        }),
      ],
      agents,
      [],
    )
    expect(digest.lines.map((line) => line.key)).toEqual(['bad', 'ok'])
    expect(digest.lines[1]?.detail).toBe('Revenue up 4%')
    expect(digest.lines[0]?.fix).toBeNull()
  })
})

describe('runTarget', () => {
  const run = { agent_id: 'ag-default', id: 'r1', url: '/chat?session=s1' }
  it('opens a default agent run in its conversation when the page has no row for it', () => {
    expect(runTarget(run, { is_default: true }, false)).toBe('/chat?session=s1')
    expect(runTarget({ ...run, url: null }, { is_default: true }, false)).toBe(
      '/agents?open=ag-default&run=r1',
    )
  })
  it('keeps the agents page link otherwise', () => {
    expect(runTarget(run, { is_default: true }, true)).toBe('/agents?open=ag-default&run=r1')
    expect(runTarget(run, { is_default: false }, false)).toBe('/agents?open=ag-default&run=r1')
  })
})

describe('dayStart and runHref', () => {
  it('starts the day at local midnight', () => {
    const start = dayStart(new Date(2026, 9, 22, 15, 30))
    expect([start.getHours(), start.getMinutes(), start.getDate()]).toEqual([0, 0, 22])
  })

  it('links a line to the run on the agent', () => {
    expect(runHref({ agent_id: 'ag 1', id: 'r1' })).toBe('/agents?open=ag%201&run=r1')
  })
})
