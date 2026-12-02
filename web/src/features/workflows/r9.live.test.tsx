import { describe, expect, it } from 'vitest'
import { diagramModel } from './diagram'
import { overlayStatuses, takenWords } from './RunOverlay'
import { runLanes } from './runLanes'
import { decidedCase, plainRunError, stepMark } from './runs'
import { unrollRun } from './runUnroll'
import { decisionAnswer, decisionOf } from './taskAnswer'
import type { Definition, RunStep } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 11, 2, 9, 0, clock)).toISOString()
  return {
    id: `r9s${clock}`,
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

const free = [{ name: 'answer', kind: 'text', required: true, choices: [] }] as never

describe('a person step without an answer shape', () => {
  it('says Approve and Reject when its name says approval', () => {
    const decision = decisionOf(free, 'approve_reply')
    expect(decision?.words).toBe('approve')
    expect(decisionAnswer(decision!, true, '')).toEqual({ answer: 'Approve' })
    expect(decisionAnswer(decision!, false, 'Too vague')).toEqual({ answer: 'Reject: Too vague' })
  })

  it('says OK and Not OK when its name says ok', () => {
    const decision = decisionOf(free, 'ok_to_pass_on')
    expect(decision?.words).toBe('ok')
    expect(decisionAnswer(decision!, false, '')).toEqual({ answer: 'Not OK' })
  })
})

describe('a decision that was stopped', () => {
  const definition: Definition = {
    workflow: 'w',
    trigger: { manual: {} },
    do: [
      {
        route: {
          switch: [
            { when: '${{ inputs.big }}', do: [{ send: { call: 'slack.post_message' } }] },
            { default: [{ log: { agent: 'b' } }] },
          ],
        },
      },
    ],
  } as unknown as Definition

  it('shows no taken outcome', () => {
    const info = diagramModel(definition).info.get('n:route')
    const stopped = step('route', { state: 'failed', decision: { case: 0, cancelled: true } })
    expect(takenWords(info, stopped)).toBeUndefined()
    expect(decidedCase(stopped)).toBeUndefined()
  })

  it('still shows the outcome of a decision that decided', () => {
    const info = diagramModel(definition).info.get('n:route')
    expect(takenWords(info, step('route', { decision: { case: 0 } }))).toMatch(/^Took: /)
  })

  it('reads Done in lists once it picked an outcome, even while its row is open', () => {
    const picked = step('route', { state: 'running', decision: { case: 0 } })
    expect(stepMark(picked).label).toBe('Done')
    expect(stepMark(step('route', { state: 'running' })).label).not.toBe('Done')
  })
})

describe('a parallel group in a run without lanes', () => {
  const definition = {
    workflow: 'w',
    trigger: { manual: {} },
    do: [
      {
        checks: {
          fork: {
            a: { do: [{ one: { agent: 'x' } }] },
            b: { do: [{ two: { agent: 'y' } }] },
          },
        },
      },
    ],
  } as unknown as Definition

  it('keeps the container Design draws', () => {
    const model = diagramModel(definition)
    const graph = runLanes({ mode: 'none', model, definition, steps: [], loops: 'unroll' })
    expect(graph.nodes.filter((node) => node.branches === true)).toHaveLength(
      model.nodes.filter((node) => node.branches === true).length,
    )
    expect(model.nodes.some((node) => node.branches === true)).toBe(true)
    const drawing = unrollRun({ model, graph, steps: [] })
    expect(overlayStatuses(drawing.model, drawing.steps, false)).toBeDefined()
  })
})

describe('a loop in a run', () => {
  const definition = {
    workflow: 'w',
    trigger: { manual: {} },
    do: [{ ask: { for: { max_iterations: 2, do: [{ one: { agent: 'x' } }] } } }],
  } as unknown as Definition

  it('is openable in a run model and not in the plain model', () => {
    const open = diagramModel(definition, { openRepeats: true })
    const plain = diagramModel(definition)
    const repeat = (model: ReturnType<typeof diagramModel>) =>
      model.nodes.find((node) => node.glyph === 'repeat')
    expect(repeat(open)?.openable).toBe(true)
    expect(repeat(plain)?.openable).toBeUndefined()
  })
})

describe('a failed step in plain words', () => {
  it('maps the shutting down string', () => {
    expect(
      plainRunError(
        "'Sum up progress': the chat server is shutting down; cannot deliver a message",
      ),
    ).toBe('The chat server was restarting. Run it again.')
  })

  it('never shows a raw step id or a job run id', () => {
    const text = plainRunError(
      'step run_job: job run 45879dedc6e24d2fa835583fc9933a80 ended failed (exit code 1)',
    )
    expect(text).not.toMatch(/run_job|45879dedc6e2/)
    expect(text).toContain('exit code 1')
  })
})
