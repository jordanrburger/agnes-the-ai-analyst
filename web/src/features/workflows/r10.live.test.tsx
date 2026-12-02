import { describe, expect, it } from 'vitest'
import { diagramModel } from './diagram'
import { computePasses, HANDED_OVER } from './passes'
import { overlayStatuses } from './RunOverlay'
import { runLanes } from './runLanes'
import { plainReason, plainRunError, rejectedWord, runRowNote } from './runs'
import { runOutcome } from './RunStrip'
import { unrollRun } from './runUnroll'
import { personAnswer } from './taskAnswer'
import type { Definition, RunStep } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 11, 2, 9, 0, clock)).toISOString()
  return {
    id: `r10s${clock}`,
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

const routed = {
  workflow: 'w',
  trigger: { manual: {} },
  do: [
    {
      route: {
        switch: [
          { when: '${{ inputs.big }}', do: [{ ask: { human: 'dana' } }] },
          { default: [{ log: { agent: 'b' } }] },
        ],
      },
    },
  ],
} as unknown as Definition

function drawn(steps: RunStep[]) {
  const model = diagramModel(routed)
  const graph = runLanes({ mode: 'none', model, definition: routed, steps, loops: 'unroll' })
  return unrollRun({ model, graph, steps })
}

describe('a decision the run went past', () => {
  it('reads Done when its next step was stopped', () => {
    const steps = [
      step('route', { state: 'cancelled', decision: { case: 0 } }),
      step('ask', { state: 'cancelled' }),
    ]
    const drawing = drawn(steps)
    const statuses = overlayStatuses(drawing.model, drawing.steps, true)
    const decision = drawing.model.nodes.find(
      (node) => drawing.model.info.get(node.id)?.outcomeWords,
    )
    expect(decision).toBeDefined()
    expect(statuses[decision!.id]?.label).toBe('Done')
  })

  it('has a handed over state while the next step waits', () => {
    const decided = step('route', { state: 'running', decision: { case: 0 } })
    const waiting = step('ask', {
      state: 'running',
      waits_for: { you: true, kind: 'question', name: null } as never,
    })
    const drawing = drawn([decided, waiting])
    const rows = computePasses({
      model: drawing.model,
      definition: routed,
      steps: drawing.steps,
      run: { started_at: decided.started_at, created_at: decided.started_at } as never,
    })
    expect(
      rows.some((row) => row.to.step?.id === decided.id && row.state.label === HANDED_OVER),
    ).toBe(true)
  })
})

describe('plain words in run summaries', () => {
  it('drops exception class names', () => {
    expect(plainReason('the approver could not answer: LLMTruncatedError')).toBe(
      'The approving agent could not answer',
    )
    expect(rejectedWord('the approver could not answer: LLMTruncatedError')).toBe(
      'Rejected: The approving agent could not answer',
    )
    expect(plainRunError('boom: ValueError in step x')).not.toMatch(/ValueError/)
  })

  it('shows the same in a failed row and in the strip outcome', () => {
    expect(runRowNote({ state: 'failed', failure_reason: 'It broke: TimeoutError' })).toBe(
      'It broke',
    )
    const run = { state: 'rejected' } as never
    const steps = [
      {
        approval: {
          outcome: 'unavailable',
          reason: 'the approver could not answer: LLMTruncatedError',
        },
      },
    ]
    expect(runOutcome(run, steps)).toBe('Rejected: The approving agent could not answer')
  })
})

describe('an answered person step', () => {
  it('says the answer once in plain words', () => {
    expect(personAnswer({ answer: 'OK: pass it on' })).toEqual({
      verdict: 'OK',
      note: 'pass it on',
    })
    expect(personAnswer({ decision: 'ok' })).toEqual({ verdict: 'OK', note: null })
    expect(personAnswer({ answer: 'Looks fine to me' })).toEqual({
      verdict: 'Looks fine to me',
      note: null,
    })
    expect(personAnswer({ answer: 'x', other: 1 })).toBeNull()
  })
})

describe('steps that were never reached', () => {
  it('are not drawn once nothing leads to them', () => {
    const lone = {
      workflow: 'w',
      trigger: { manual: {} },
      do: [{ one: { agent: 'x' } }, { two: { agent: 'y' } }],
    } as unknown as Definition
    const model = diagramModel(lone)
    const graph = runLanes({ mode: 'none', model, definition: lone, steps: [], loops: 'unroll' })
    const cut = {
      ...graph,
      edges: graph.edges.filter((edge) => edge.reference || !edge.to.includes('two')),
    }
    const drawing = unrollRun({ model, graph: cut, steps: [step('one')] })
    expect(drawing.nodes.some((node) => node.id.includes('two'))).toBe(false)
    expect(drawing.nodes.some((node) => node.id.includes('one'))).toBe(true)
  })
})
