import { describe, expect, it } from 'vitest'
import { diagramModel } from './diagram'
import { overlayStatuses } from './RunOverlay'
import { runLanes } from './runLanes'
import { unrollRun } from './runUnroll'
import type { Definition, RunStep } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 11, 1, 10, 0, clock)).toISOString()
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

const ROUTE: Definition = {
  do: [
    {
      route: {
        switch: [
          { when: '${{ inputs.big }}', do: [{ send: { call: 'slack.post_message' } }] },
          { default: [{ log: { agent: 'b' } }] },
        ],
      },
    },
    { last: { agent: 'z' } },
  ],
}

const ran = () => [step('route', { decision: { case: 0 } }), step('send'), step('last')]

describe('a finished run drawn with No lanes', () => {
  it('keeps only the outcome the decision took', () => {
    const model = diagramModel(ROUTE)
    const steps = ran()
    const graph = runLanes({ mode: 'none', model, definition: ROUTE, steps, loops: 'unroll' })
    expect(graph.rows).toBe(false)
    expect(graph.nodes.some((node) => node.shape === 'group')).toBe(false)
    const drawing = unrollRun({ model, graph, steps })
    const ids = drawing.nodes.map((node) => node.id)
    expect(ids).toContain('n:send')
    expect(ids).not.toContain('n:log')
  })

  it('still draws the design groups in Design', () => {
    const model = diagramModel(ROUTE)
    const graph = runLanes({ mode: 'none', model, definition: ROUTE })
    expect(graph.nodes).toBe(model.nodes)
  })
})

describe('the point after a decision', () => {
  it('reads Done once the run went past it, and stays unmarked before that', () => {
    const model = diagramModel(ROUTE)
    const steps = ran()
    const graph = runLanes({ mode: 'who', model, definition: ROUTE, steps, loops: 'unroll' })
    const drawing = unrollRun({ model, graph, steps })
    const done = overlayStatuses(drawing.model, drawing.steps, true)
    expect(done['n:route~after']).toMatchObject({ finished: true })
    const early = steps.slice(0, 1)
    const half = unrollRun({ model, graph, steps: early })
    expect(overlayStatuses(half.model, half.steps, false)['n:route~after']).toBeUndefined()
  })
})
