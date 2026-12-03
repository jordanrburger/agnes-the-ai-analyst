import { describe, expect, it, vi } from 'vitest'
import { laneFit, layoutFlow } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { descendants, laneGraph, repeats } from './laneGraph'
import { runLanes } from './runLanes'
import { answeredNotOk, runOutcome } from './RunStrip'
import { runFailure } from './runs'
import { personDecisionAnswer } from './taskAnswer'
import type { Definition, WorkflowRun, WorkflowRunDetail } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

const step = (n: number) => ({ [`s${n}`]: { call: 'agnes.query' } })
const run = (from: number, count: number) => Array.from({ length: count }, (_, i) => step(from + i))

const LONG = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    ...run(0, 7),
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: [
            step(100),
            { inner: { for: { max_iterations: 3, do: [step(101), step(102)] } } },
            step(103),
          ],
        },
      },
    },
    ...run(200, 9),
    {
      fix: {
        rework: {
          max_repeats: 2,
          do: [{ redo: { call: 'agnes.query' } }, { ok: { call: 'agnes.query' } }],
        },
      },
    },
    ...run(300, 9),
  ],
} as unknown as Definition

describe('a wrapped No lanes diagram keeps each loop together', () => {
  it('encloses exactly its own body, nested loops and rework included', async () => {
    const model = diagramModel(LONG)
    const out = runLanes({ mode: 'none', model, definition: LONG, loops: 'back' })
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, [], true)
    expect(layout.wrapped).toBe(true)
    const placed = new Map(layout.nodes.map((node) => [node.id, node]))
    const loops = model.nodes.filter(repeats)
    expect(loops.length).toBeGreaterThanOrEqual(3)
    for (const loop of loops) {
      const body = descendants(model.nodes, loop.id)
      const members = [loop.id, ...body]
      const boxes = members.map((id) => placed.get(id)).filter((box) => box !== undefined)
      expect(boxes).toHaveLength(members.length)
      const left = Math.min(...boxes.map((b) => b.x))
      const right = Math.max(...boxes.map((b) => b.x + b.width))
      const top = Math.min(...boxes.map((b) => b.y))
      const bottom = Math.max(...boxes.map((b) => b.y + b.height))
      const strangers = layout.nodes.filter(
        (node) =>
          !members.includes(node.id) &&
          node.x + node.width > left &&
          node.x < right &&
          node.y + node.height > top &&
          node.y < bottom,
      )
      expect(strangers.map((n) => n.id)).toEqual([])
      const back = layout.edges.filter((edge) => edge.to === loop.id && members.includes(edge.from))
      expect(back.length).toBeGreaterThan(0)
      for (const edge of back)
        for (const point of edge.points) {
          expect(point.y).toBeGreaterThanOrEqual(top - 40)
          expect(point.y).toBeLessThanOrEqual(bottom + 40)
        }
    }
  })
})

describe('parallel groups in lanes', () => {
  const FORKS = {
    workflow: 'w',
    trigger: { schedule: 'every 3h' },
    do: [
      {
        reads: {
          fork: { a: step(1).s1, b: step(2).s2, c: step(3).s3, d: step(4).s4 },
        },
      },
      { checks: { fork: { x: step(5).s5, y: step(6).s6, z: step(7).s7 } } },
      step(8),
    ],
  } as unknown as Definition

  it('wires a group into the next group through one join point', () => {
    const model = diagramModel(FORKS)
    const flat = laneGraph(model.nodes, model.edges)
    const join = flat.nodes.filter((node) => node.id.endsWith('~join'))
    expect(join).toHaveLength(1)
    const into = flat.edges.filter((edge) => edge.to === join[0]?.id)
    const out = flat.edges.filter((edge) => edge.from === join[0]?.id)
    expect(into).toHaveLength(4)
    expect(out).toHaveLength(3)
    const direct = flat.edges.filter((edge) =>
      ['a', 'b', 'c', 'd'].some((k) => edge.from === `n:${k}`),
    )
    expect(direct.every((edge) => edge.to === join[0]?.id)).toBe(true)
  })
})

describe('Fit in lane modes', () => {
  it('fits the height at a readable zoom and starts at the left past the label column', () => {
    const bounds = { x: 4, y: 0, width: 4000, height: 300 }
    const view = laneFit(bounds, 1000, 300)
    expect(view.zoom).toBe(0.85)
    expect(view.x).toBeGreaterThan(0)
    expect(view.x + bounds.x * view.zoom).toBeLessThanOrEqual(16)
  })

  it('fits a narrow diagram whole, centred, with lanes starting at the top', () => {
    const view = laneFit({ x: 0, y: 0, width: 800, height: 300 }, 1000, 300)
    expect(view.zoom).toBeGreaterThan(0.85)
    expect(view.y).toBe(0)
  })
})

describe('a rejected approval', () => {
  const detail = (state: string, steps: unknown[]) =>
    ({
      run: { id: 'r', state, trigger_kind: 'manual', mode: 'live' },
      steps,
      console: null,
    }) as unknown as WorkflowRunDetail
  const refused = {
    id: 's1',
    run_id: 'r',
    step_path: 'do[0].save',
    branch: '',
    iteration: 0,
    state: 'rejected',
    approval: {
      outcome: 'rejected',
      reason: 'Too vague',
      decided_via: 'person',
      decided_by_name: 'Dana',
    },
  }

  it('ends the run in a refusal banner when it stopped the run', () => {
    const failure = runFailure(detail('rejected', [refused]))
    expect(failure.heading).toMatch(/Dana refused/)
    expect(failure.reason).not.toMatch(/went on/)
  })

  it('shows the same banner, and says the workflow went on, when it handled the refusal', () => {
    const failure = runFailure(detail('succeeded', [refused]))
    expect(failure.heading).toMatch(/Dana refused/)
    expect(failure.reason).toMatch(/Too vague.*went on its “otherwise” path/)
    const line = runOutcome(
      { state: 'succeeded' } as WorkflowRun,
      [{ ...refused, state: 'succeeded' }] as never,
    )
    expect(line).toMatch(/^Rejected at [^:]+, the run went on$/)
  })

  it('treats a person step answered Reject like a refusal that was handled', () => {
    const steps = [
      {
        id: 's2',
        run_id: 'r',
        step_path: 'do[0].ask',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        output: { approved: false, note: 'Wrong warehouse' },
      },
    ]
    expect(runFailure(detail('succeeded', steps)).reason).toMatch(/Wrong warehouse.*went on/)
    expect(answeredNotOk(steps as never)).toMatch(/, the run went on$/)
  })
})

describe('a choice answer keeps the case of its button', () => {
  it('reads Ok, not OK, for the option ok', () => {
    expect(personDecisionAnswer({ answer: 'ok' })?.verdict).toBe('Ok')
    expect(personDecisionAnswer({ answer: 'OK' })?.verdict).toBe('OK')
  })
})
