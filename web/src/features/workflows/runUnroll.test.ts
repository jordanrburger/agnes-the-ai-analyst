import { describe, expect, it } from 'vitest'
import { supportsLaneRows, type FlowEdgeSpec } from '../../patterns/flowLayout'
import { diagramModel, overlayFor } from './diagram'
import { computePasses } from './passes'
import { runLanes } from './runLanes'
import { drawnEdges, roundOf, unrollRun } from './runUnroll'
import type { Definition, RunStep } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 10, 30, 9, 0, clock)).toISOString()
  return {
    id: `s${clock}`,
    run_id: 'r',
    step_path,
    branch: '',
    iteration: 0,
    state: 'succeeded',
    attempts: 1,
    max_attempts: 1,
    decision: null,
    output: null,
    started_at: at,
    finished_at: at,
    ...extra,
  }
}

const pairs = (edges: readonly FlowEdgeSpec[]) =>
  edges.map((edge) => `${edge.from}>${edge.to}${edge.label ? `|${edge.label}` : ''}`)

const draw = (definition: Definition, steps: RunStep[]) => {
  const model = diagramModel(definition)
  const graph = runLanes({ mode: 'who', model, definition, steps, loops: 'unroll' })
  return { model, graph, drawing: unrollRun({ model, graph, steps }) }
}

const REWORK: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    {
      fix: {
        rework: {
          max_repeats: 2,
          do: [{ draft: { agent: 'writer' } }, { check: { agent: 'checker' } }],
        },
      },
    },
    { send: { call: 'slack.post_message' } },
  ],
}

describe('roundOf', () => {
  it('reads the round of a loop or a rework block from a step branch', () => {
    expect(roundOf('outer[1]/inner~2/', 'inner')).toBe(2)
    expect(roundOf('outer[1]/inner~2/', 'outer')).toBe(1)
    expect(roundOf('a[0]/', 'b')).toBeNull()
  })
})

describe('unrollRun', () => {
  const steps = [
    step('fix'),
    step('draft', { branch: 'fix~0/' }),
    step('check', { branch: 'fix~0/', state: 'rejected' }),
    step('draft', { branch: 'fix~1/', iteration: 1 }),
    step('check', { branch: 'fix~1/', iteration: 1 }),
    step('send'),
  ]
  const { graph, drawing } = draw(REWORK, steps)

  it('draws each round of a rework block that ran twice, one after the other', () => {
    expect(supportsLaneRows(drawing.nodes)).toBe(true)
    expect(drawing.nodes.map((node) => node.id)).toEqual(
      expect.arrayContaining(['n:draft', 'n:check', 'n:draft~it2', 'n:check~it2']),
    )
    expect(pairs(drawing.edges)).toEqual(
      expect.arrayContaining([
        'n:fix>n:draft|round 1',
        'n:draft>n:check',
        'n:check>n:draft~it2|round 2',
        'n:draft~it2>n:check~it2',
        'n:check~it2>n:send|when done',
      ]),
    )
    expect(pairs(drawing.edges)).not.toContain('n:check>n:send|when done')
    expect(drawing.edges.some((edge) => edge.reference)).toBe(false)
    const laneOf = (id: string) => drawing.nodes.find((node) => node.id === id)?.lane
    expect(laneOf('n:check~it2')).toBe(laneOf('n:check'))
    expect(drawing.baseOf.get('n:check~it2')).toBe('n:check')
  })

  it('gives each round its own run steps and its own status', () => {
    expect(drawing.stepsOf.get('n:check')?.map((s) => s.state)).toEqual(['rejected'])
    expect(drawing.stepsOf.get('n:check~it2')?.map((s) => s.state)).toEqual(['succeeded'])
    const statuses = overlayFor(drawing.model, drawing.steps)
    expect(statuses['n:check']?.tone).not.toBe(statuses['n:check~it2']?.tone)
    expect(statuses['n:check~it2']?.finished).toBe(true)
    expect(drawing.model.info.get('n:check~it2')?.stepKey).toBe('n:check~it2')
  })

  it('maps a handoff of the second round to the connector of that round only', () => {
    const model = diagramModel(REWORK)
    const passes = computePasses({ model, definition: REWORK, steps, run: {} })
    const second = passes.find(
      (pass) => pass.to.nodeId === 'n:check' && pass.to.step?.iteration === 1,
    )!
    const lit = [...drawnEdges(drawing, second.edges, second.from.step, second.to.step)]
    expect(lit.map((index) => pairs([drawing.edges[index]!])[0])).toEqual([
      'n:draft~it2>n:check~it2',
    ])
    expect(graph.edges.length).toBeLessThan(drawing.edges.length)
  })

  it('draws a loop that ran once only once', () => {
    const once = draw(REWORK, [step('fix'), step('draft', { branch: 'fix~0/' })]).drawing
    expect(once.nodes.some((node) => node.id.includes('~it'))).toBe(false)
    expect(once.rounds.get('n:draft')).toEqual([['fix', 0]])
  })

  it('draws an inner block once per round of each round of the outer loop', () => {
    const nested: Definition = {
      do: [
        {
          again: {
            for: {
              max_iterations: 2,
              do: [{ fix: { rework: { max_repeats: 2, do: [{ redo: { agent: 'b' } }] } } }],
            },
          },
        },
      ],
    }
    const { drawing: out } = draw(nested, [
      step('again'),
      step('fix', { branch: 'again[0]/' }),
      step('redo', { branch: 'again[0]/fix~0/' }),
      step('redo', { branch: 'again[0]/fix~1/', iteration: 1 }),
      step('fix', { branch: 'again[1]/', iteration: 1 }),
      step('redo', { branch: 'again[1]/fix~0/' }),
    ])
    const redos = out.nodes.filter((node) => out.baseOf.get(node.id) === 'n:redo')
    expect(redos).toHaveLength(3)
    expect(new Set(out.nodes.map((node) => node.id)).size).toBe(out.nodes.length)
    expect(redos.map((node) => out.stepsOf.get(node.id)?.length)).toEqual([1, 1, 1])
  })
})

describe('unrollRun with a decision', () => {
  const ROUTE: Definition = {
    do: [
      {
        route: {
          switch: [
            { when: true, do: [{ send: { call: 'slack.post_message' } }] },
            { default: [{ log: { agent: 'b' } }] },
          ],
        },
      },
      { last: { agent: 'z' } },
    ],
  }

  it('keeps every branch until one of them runs, then only the branch taken', () => {
    const waiting = draw(ROUTE, [step('route', { state: 'running' })]).drawing
    expect(waiting.nodes.map((node) => node.id)).toEqual(
      expect.arrayContaining(['n:send', 'n:log']),
    )
    const taken = draw(ROUTE, [step('route'), step('send')]).drawing
    const ids = taken.nodes.map((node) => node.id)
    expect(ids).toContain('n:send')
    expect(ids).not.toContain('n:log')
    expect(taken.edges.some((edge) => edge.from === 'n:log' || edge.to === 'n:log')).toBe(false)
    expect(pairs(taken.edges)).toEqual(
      expect.arrayContaining([
        'n:route>n:send|Always',
        'n:send>n:route~after',
        'n:route~after>n:last',
      ]),
    )
  })
})
