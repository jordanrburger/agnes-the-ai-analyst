import { describe, expect, it } from 'vitest'
import { layoutFlow, usedLanes } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { outputSummary } from './passes'
import { orderWaiting } from './runPick'
import { approvalCause, plainRunError, rejectedWord, runRowNote } from './runs'
import { runLanes, type LaneMode } from './runLanes'
import { unrollRun } from './runUnroll'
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

const drawn = async (definition: Definition, steps: RunStep[], mode: LaneMode) => {
  const model = diagramModel(definition)
  const graph = runLanes({ mode, model, definition, steps, loops: 'unroll' })
  const drawing = unrollRun({ model, graph, steps })
  const order = usedLanes(drawing.nodes, graph.lanes).map((lane) => lane.id)
  return layoutFlow(
    drawing.nodes,
    drawing.edges,
    false,
    false,
    undefined,
    graph.rows ? order : [],
    graph.rows,
  )
}

const LOOP_IN_BRANCH: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    {
      route: {
        switch: [
          {
            when: true,
            do: [
              {
                clarify: {
                  for: {
                    max_iterations: 1,
                    do: [{ ask: { agent: 'a' } }, { answer: { human: 'x@y.cz' } }],
                  },
                },
              },
              { reply: { agent: 'a' } },
            ],
          },
          { default: [{ other: { agent: 'b' } }] },
        ],
      },
    },
    { last: { agent: 'z' } },
  ],
}

const LOOP_IN_OTHER: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    {
      route: {
        switch: [
          { when: true, do: [{ reply: { agent: 'a' } }] },
          {
            default: [
              {
                clarify: {
                  for: {
                    max_iterations: 2,
                    do: [{ ask: { agent: 'a' } }, { answer: { human: 'x@y.cz' } }],
                  },
                },
              },
            ],
          },
        ],
      },
    },
    { last: { agent: 'z' } },
  ],
}

const DECISION_IN_LOOP: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    {
      clarify: {
        for: {
          max_iterations: 3,
          do: [
            { ask: { agent: 'a' } },
            {
              route: {
                switch: [
                  { when: true, do: [{ reply: { agent: 'a' } }] },
                  { default: [{ other: { agent: 'b' } }] },
                ],
              },
            },
          ],
        },
      },
    },
    { last: { agent: 'z' } },
  ],
}

describe('r6 more shapes', () => {
  for (const mode of ['who', 'kind', 'none'] as const) {
    it(`loop in the branch not taken, ${mode}`, async () => {
      const steps = [step('route', { decision: { case: 0 } as never }), step('reply'), step('last')]
      await expect(drawn(LOOP_IN_OTHER, steps, mode)).resolves.toBeTruthy()
    })
    it(`loop in the branch taken, two rounds, ${mode}`, async () => {
      const steps = [
        step('route', { decision: { case: 1 } as never }),
        step('clarify'),
        step('ask', { branch: 'clarify~0/' }),
        step('answer', { branch: 'clarify~0/' }),
        step('ask', { branch: 'clarify~1/', iteration: 1 }),
        step('answer', { branch: 'clarify~1/', iteration: 1 }),
        step('last'),
      ]
      await expect(drawn(LOOP_IN_OTHER, steps, mode)).resolves.toBeTruthy()
    })
    it(`decision inside a loop, ${mode}`, async () => {
      const steps = [
        step('clarify'),
        step('ask', { branch: 'clarify~0/' }),
        step('route', { branch: 'clarify~0/', decision: { case: 0 } as never }),
        step('reply', { branch: 'clarify~0/' }),
        step('ask', { branch: 'clarify~1/', iteration: 1 }),
        step('route', { branch: 'clarify~1/', iteration: 1, decision: { case: 1 } as never }),
        step('other', { branch: 'clarify~1/', iteration: 1 }),
        step('last'),
      ]
      await expect(drawn(DECISION_IN_LOOP, steps, mode)).resolves.toBeTruthy()
    })
  }
})

describe('r6 a decision inside a loop', () => {
  it('joins each round decision to its own copy and leaves no edge or parent dangling', () => {
    const steps = [
      step('clarify'),
      step('ask', { branch: 'clarify~0/' }),
      step('route', { branch: 'clarify~0/', decision: { case: 0 } as never }),
      step('reply', { branch: 'clarify~0/' }),
      step('ask', { branch: 'clarify~1/', iteration: 1 }),
      step('route', { branch: 'clarify~1/', iteration: 1, decision: { case: 0 } as never }),
      step('reply', { branch: 'clarify~1/', iteration: 1 }),
    ]
    const model = diagramModel(DECISION_IN_LOOP)
    const graph = runLanes({
      mode: 'who',
      model,
      definition: DECISION_IN_LOOP,
      steps,
      loops: 'unroll',
    })
    const drawing = unrollRun({ model, graph, steps })
    const ids = new Set(drawing.nodes.map((node) => node.id))
    for (const node of drawing.nodes) if (node.parent) expect(ids.has(node.parent)).toBe(true)
    for (const edge of drawing.edges) {
      expect(ids.has(edge.from)).toBe(true)
      expect(ids.has(edge.to)).toBe(true)
    }
    const second = drawing.nodes.filter((node) => node.id.endsWith('~it2'))
    expect(second.length).toBeGreaterThan(0)
    for (const node of second) if (node.unit) expect(node.unit.endsWith('~it2')).toBe(true)
  })
})

describe('r6 diagram draws', () => {
  for (const mode of ['who', 'kind', 'none'] as const) {
    it(`loop inside a decision branch, ${mode}`, async () => {
      const steps = [
        step('route', { decision: { case: 0 } as never }),
        step('clarify', { branch: '' }),
        step('ask', { branch: 'clarify~0/' }),
        step('answer', { branch: 'clarify~0/' }),
        step('reply'),
        step('last'),
      ]
      await expect(drawn(LOOP_IN_BRANCH, steps, mode)).resolves.toBeTruthy()
    })
  }
})

describe('r6 words', () => {
  it('orders the waiting runs live before test, newest first', () => {
    const run = (id: string, mode: string, at: string) => ({
      id,
      mode,
      created_at: at,
      started_at: at,
    })
    const runs = [
      run('a', 'test', '2026-11-30T10:00:00Z'),
      run('b', 'live', '2026-11-29T10:00:00Z'),
      run('c', 'live', '2026-11-30T09:00:00Z'),
    ]
    expect(orderWaiting(['a', 'b', 'c'], runs)).toEqual(['c', 'b', 'a'])
  })

  it('names a rejected run with its reason', () => {
    expect(rejectedWord('Risks section is too vague.')).toBe('Rejected: Risks section is too vague')
    expect(rejectedWord(null)).toBe('Rejected')
    expect(runRowNote({ state: 'rejected', failure_reason: 'Too vague' })).toBe(
      'Rejected: Too vague',
    )
  })

  it('ends a refusal reason with a full stop', () => {
    const text = approvalCause(
      {
        outcome: 'denied',
        decided_via: 'user',
        decided_by_name: 'Admin',
        agent_slug: null,
        reason: 'Risks section is too vague',
        decided_at: null,
      },
      'Save the page',
    )
    expect(text).toBe("Admin refused the approval of 'Save the page': Risks section is too vague.")
  })

  it('never shows a raw message id', () => {
    expect(
      plainRunError("'AP match': user message msg_63f06654f918 persisted but not delivered"),
    ).toBe("The agent's reply was lost before it reached the step. Run it again.")
  })

  it('reads a query result as a sentence', () => {
    expect(
      outputSummary({
        rows: [{}, {}, {}],
        columns: ['a', 'b'],
        sources: ['x'],
        row_count: 3,
        truncated: false,
      }),
    ).toBe('Returned 3 rows.')
  })
})
