import { describe, expect, it } from 'vitest'
import { diagramModel } from './diagram'
import { computePasses, outputSummary } from './passes'
import type { RunStep } from './types'

const DEFINITION = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    {
      rounds: {
        for: {
          max_iterations: 3,
          do: [
            {
              draft: {
                agent: 'writer',
                task: 'Write',
                output_schema: { body: 'string', 'risk_count?': 'int' },
              },
            },
            { check: { call: 'agnes.query', input: { sql: 'select 1' } } },
          ],
        },
      },
    },
    { notify: { call: 'agnes.query', input: { sql: 'select 2' } } },
  ],
}

function step(
  path: string,
  branch: string,
  iteration: number,
  at: number,
  state = 'succeeded',
): RunStep {
  const stamp = (n: number) => new Date(Date.UTC(2026, 10, 29, 8, n)).toISOString()
  return {
    id: `${path}-${branch}-${iteration}`,
    run_id: 'r',
    step_path: path,
    branch,
    iteration,
    state,
    attempts: 1,
    max_attempts: 1,
    decision: null,
    output: null,
    started_at: stamp(at),
    finished_at: state === 'pending' ? null : stamp(at + 1),
  }
}

describe('computePasses', () => {
  const model = diagramModel(DEFINITION)
  const run = { trigger_kind: 'schedule', started_at: '2026-11-29T08:00:00Z' }

  it('lists the edges a run crossed, one row per loop round, newest first, with the field names', () => {
    const steps = [
      step('draft', 'rounds[0]/', 0, 1),
      step('check', 'rounds[0]/', 0, 3),
      step('draft', 'rounds[1]/', 1, 5),
      step('check', 'rounds[1]/', 1, 7),
      step('rounds', '', 0, 8),
      step('notify', '', 0, 9, 'running'),
    ]
    const rows = computePasses({ model, definition: DEFINITION, steps, run })
    const between = rows.filter((row) => row.from.title === 'Draft' && row.to.title === 'Check')
    expect(between).toHaveLength(2)
    expect(between[0]!.to.step?.iteration).toBe(1)
    expect(between[0]!.what).toBe('body, risk_count')
    const last = rows.find((row) => row.to.title === 'Notify')
    expect(last?.from.title).toBe('Rounds')
    expect(last?.what).toBe('Rounds')
    expect(rows.some((row) => row.from.who === 'Schedule')).toBe(true)
  })

  it('shows nothing for a step the run has not reached', () => {
    const rows = computePasses({ model, definition: DEFINITION, steps: [], run })
    expect(rows).toEqual([])
  })
})

describe('outputSummary', () => {
  it('says in one sentence what a step returned', () => {
    const body = Array.from({ length: 40 }, (_, i) => `word${i}`).join(' ')
    expect(outputSummary({ body, risk_count: 1 })).toBe(
      'Returned body (40 words) and risk count 1.',
    )
    expect(outputSummary({ decision: 'ok', ref: 'abcdefghijkl:3' })).toBe('Returned decision “ok”.')
    expect(outputSummary('two words')).toBe('Returned 2 words.')
    expect(outputSummary(null)).toBeNull()
  })
})
