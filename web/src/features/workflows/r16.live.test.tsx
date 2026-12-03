import { describe, expect, it, vi } from 'vitest'
import { layoutFlow } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { runLanes } from './runLanes'
import { resultLine } from './passes'
import { rejectedAt } from './runs'
import { answeredNotOk, runOutcome } from './RunStrip'
import type { Definition, RunStep, WorkflowRun } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

const body = (n: number) => ({ [`s${n}`]: { call: 'agnes.query' } })

const NESTED = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    ...Array.from({ length: 5 }, (_, i) => body(i)),
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: [
            body(10),
            { inner: { for: { max_iterations: 3, do: [body(11), body(12)] } } },
            body(13),
          ],
        },
      },
    },
    {
      fix: {
        rework: {
          max_repeats: 2,
          do: [{ redo: { call: 'agnes.query' } }, { ok: { call: 'agnes.query' } }],
        },
      },
    },
    { last: { call: 'slack.post_message' } },
  ],
} as unknown as Definition

const ACTIONS = new Map([['agnes.query', { title: 'Query', icon: 'data' }]])

describe('Design without lanes', () => {
  it('draws the trigger first and the steps in definition order', async () => {
    const model = diagramModel(NESTED, { edit: true, actions: ACTIONS })
    const out = runLanes({ mode: 'none', model, definition: NESTED, design: true, loops: 'back' })
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, [], true)
    const roots = layout.nodes
      .filter((n) => n.parent === undefined && n.id.startsWith('n:'))
      .sort((a, b) => a.y - b.y)
    const rows: (typeof roots)[] = []
    for (const node of roots) {
      const row = rows[rows.length - 1]
      if (row && node.y - (row[0] as (typeof roots)[number]).y < 60) row.push(node)
      else rows.push([node])
    }
    const reading = rows.flatMap((row) => row.sort((a, b) => a.x - b.x)).map((n) => n.id)
    expect(reading).toEqual([
      'n:~trigger',
      'n:s0',
      'n:s1',
      'n:s2',
      'n:s3',
      'n:s4',
      'n:rounds',
      'n:s10',
      'n:inner',
      'n:s11',
      'n:s12',
      'n:s13',
      'n:fix',
      'n:redo',
      'n:ok',
      'n:last',
    ])
  })
})

describe('a rejected approval is worded one way', () => {
  it('names the step and the reason, or the step alone', () => {
    expect(rejectedAt('Approve it', 'Risks section is too vague.')).toBe(
      'Rejected at Approve it: Risks section is too vague',
    )
    expect(rejectedAt('Approve it', null)).toBe('Rejected at Approve it')
    expect(rejectedAt(null, 'Too risky')).toBe('Rejected: Too risky')
  })

  it('reads the same for a run that stopped and for a handled rejection', () => {
    const steps = [
      {
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        approval: { outcome: 'rejected', reason: 'Risks section is too vague' },
      },
    ]
    const stopped = runOutcome({ state: 'rejected' } as WorkflowRun, steps)
    expect(stopped).toMatch(/^Rejected at .+: Risks section is too vague$/)
    const handled = answeredNotOk([
      {
        state: 'succeeded',
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        output: { approved: false, note: 'Risks section is too vague' },
      },
    ])
    expect(handled).toBe(`${stopped}, the run went on`)
  })
})

describe('what a step handed over, in button words', () => {
  const step = (output: unknown) => ({ output, decision: null }) as unknown as RunStep

  it('never shows a bare Simulated or a lowercase choice', () => {
    expect(resultLine(step({ simulated: true }))).toBe('Simulated: nothing was changed')
    expect(resultLine(step({ outcome: 'ok' }))).toBe('OK')
  })
})
