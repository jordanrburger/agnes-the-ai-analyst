import { describe, expect, it } from 'vitest'
import {
  layoutFlow,
  usedLanes,
  type FlowEdgeSpec,
  type FlowNodeSpec,
} from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { overlayStatuses, takenWords } from './RunOverlay'
import { decidedCase, stepMark } from './runs'
import type { Definition, RunStep } from './types'
import { step } from './testing/runSteps'
import { computePasses, HANDED_OVER } from './passes'
import { runLanes, type LaneMode } from './runLanes'
import { unrollRun } from './runUnroll'
import { laneGraph } from './laneGraph'
import { notOkAnswer } from './taskAnswer'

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

function dangling(nodes: readonly FlowNodeSpec[], edges: readonly FlowEdgeSpec[]): string[] {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const problems: string[] = []
  for (const edge of edges) {
    for (const end of [edge.from, edge.to]) if (!byId.has(end)) problems.push(`edge to ${end}`)
  }
  for (const node of nodes) {
    const seen = new Set<string>()
    for (let at = node.parent; at !== undefined; at = byId.get(at)?.parent) {
      if (seen.has(at) || byId.get(at)?.shape !== 'group') {
        problems.push(`parent ${at} of ${node.id}`)
        break
      }
      seen.add(at)
    }
  }
  return problems
}

const NESTED: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { start: { agent: 'a' } },
    {
      ambiguous: {
        switch: [
          { when: 'true', do: [{ ask: { agent: 'b' } }] },
          { default: [{ other: { agent: 'c' } }] },
        ],
      },
    },
    {
      rounds: {
        for: {
          max_iterations: 3,
          do: [
            {
              inner: {
                switch: [
                  { when: 'false', do: [{ x: { agent: 'b' } }] },
                  { default: [{ y: { agent: 'c' } }] },
                ],
              },
            },
          ],
        },
      },
    },
    { fin: { agent: 'a' } },
  ],
}

const draw = (definition: Definition, steps: RunStep[], mode: LaneMode = 'who') => {
  const model = diagramModel(definition)
  const graph = runLanes({ mode, model, definition, steps, loops: 'unroll' })
  return unrollRun({ model, graph, steps })
}

const FORK: Definition = {
  workflow: 'w',
  trigger: { schedule: '0 7 * * 1' },
  do: [
    {
      checks: {
        fork: {
          one: { call: 'agnes.query', input: { sql: 'select 1' } },
          two: { call: 'agnes.query', input: { sql: 'select 2' } },
        },
      },
    },
    { after: { agent: 'writer' } },
  ],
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

function drawnRouted(steps: RunStep[]) {
  const model = diagramModel(routed)
  const graph = runLanes({ mode: 'none', model, definition: routed, steps, loops: 'unroll' })
  return unrollRun({ model, graph, steps })
}

const ASKING: Definition = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    { read: { agent: 'reviewer', task: 'Read' } },
    { ask: { human: 'dana@example.com', task: 'Decide' } },
  ],
}

const stepIn = (path: string, state: string, extra: Partial<RunStep> = {}): RunStep => ({
  id: `s-${path}`,
  run_id: 'r',
  step_path: path,
  branch: '',
  iteration: 0,
  state,
  attempts: 1,
  max_attempts: 1,
  decision: null,
  output: null,
  started_at: null,
  finished_at: null,
  ...extra,
})

const LONG_ACTIONS = new Map([
  ['agnes.query', { title: 'Query', icon: 'data' }],
  ['artifact.write', { title: 'Write', icon: 'artifact' }],
])

describe('loop headers', () => {
  it('say once, and a plural only when it is one', () => {
    const detail = (max: number) =>
      diagramModel({
        goal: 'x',
        do: [{ again: { for: { max_iterations: max, do: [{ work: { agent: 'b' } }] } } }],
      } as never).nodes.find((node) => node.shape === 'group')?.detail
    expect(detail(1)).toBe('repeat once')
    expect(detail(3)).toBe('repeat up to 3 times')
  })
})

describe('more run shapes', () => {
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

describe('a decision inside a loop', () => {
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

describe('diagram draws', () => {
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

describe('run drawing integrity', () => {
  const decided = (index: number): Partial<RunStep> => ({
    decision: { case: index } as unknown as RunStep['decision'],
  })
  const runs: Record<string, RunStep[]> = {
    'decision without a recorded outcome': [step('start'), step('ambiguous')],
    'decision that ran its first outcome': [
      step('start'),
      step('ambiguous', decided(0)),
      step('ask'),
      step('fin'),
    ],
    'decision that took the default': [step('start'), step('ambiguous', decided(1)), step('other')],
    'only the start ran': [step('start')],
    'nothing ran': [],
  }
  for (const [name, steps] of Object.entries(runs)) {
    for (const mode of ['who', 'kind', 'none'] as const) {
      it(`never emits an edge or a parent it did not draw: ${name}, ${mode}`, () => {
        const drawing = draw(NESTED, steps, mode)
        expect(dangling(drawing.nodes, drawing.edges)).toEqual([])
      })
    }
  }
})

describe('a parallel group in lane modes', () => {
  it('is not drawn as a step of its own', () => {
    const model = diagramModel(FORK)
    const flat = laneGraph(model.nodes, model.edges)
    expect(flat.nodes.some((node) => node.id === 'n:checks')).toBe(false)
    expect(flat.nodes.some((node) => node.id === 'n:one')).toBe(true)
    expect(flat.nodes.some((node) => node.id === 'n:two')).toBe(true)
  })
})

describe('lanes stay put between runs of one version', () => {
  const model = diagramModel(FORK)
  const order = (starter: string | null) =>
    runLanes({
      mode: 'who',
      model,
      definition: FORK,
      starter,
      viewer: { name: 'Dana', email: 'dana@example.com' },
    }).lanes.map((lane) => lane.id)

  it('does not move the start into the starter lane', () => {
    expect(order('Dana')).toEqual(order(null))
  })
})

describe('a decision whose branch waits', () => {
  const DEFINITION: Definition = {
    workflow: 'w',
    trigger: { manual: true },
    do: [
      {
        route: {
          switch: [
            { when: true, do: [{ ask: { human: 'dana@example.com', task: 'OK?' } }] },
            { default: [{ log: { agent: 'reviewer' } }] },
          ],
        },
      },
    ],
  }

  it('reads Done once it took an outcome', () => {
    const model = diagramModel(DEFINITION)
    const statuses = overlayStatuses(
      model,
      [step('route', { state: 'running', decision: { case: 0 } })],
      false,
    )
    const id = [...model.info.entries()].find(([, meta]) => meta.stepKey === 'route')?.[0]
    expect(id).toBeDefined()
    expect(statuses[id as string]?.tone).toBe('ready')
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

describe('a decision the run went past', () => {
  it('reads Done when its next step was stopped', () => {
    const steps = [
      step('route', { state: 'cancelled', decision: { case: 0 } }),
      step('ask', { state: 'cancelled' }),
    ]
    const drawing = drawnRouted(steps)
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
    const drawing = drawnRouted([decided, waiting])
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

describe('the end a run reached through the otherwise outcome', () => {
  it('is drawn as reached once the run finished there', () => {
    const definition: Definition = {
      workflow: 'w',
      trigger: { manual: {} },
      do: [
        {
          check: {
            switch: [
              { big: { when: '${ 1 > 2 }', do: [{ fix: { agent: 'x' } }] } },
              { rest: { default: 'end' } },
            ],
          },
        },
      ],
    } as unknown as Definition
    const model = diagramModel(definition)
    const end = model.nodes.find((node) => node.shape === 'end')
    if (!end) return
    const steps = [
      {
        id: 's1',
        run_id: 'r',
        step_path: 'check',
        branch: '',
        iteration: 0,
        state: 'succeeded',
        attempts: 1,
        max_attempts: 1,
        decision: { case: 'none' },
        output: null,
        started_at: '2026-12-01T09:00:00Z',
        finished_at: '2026-12-01T09:00:01Z',
      },
    ] as unknown as RunStep[]
    const done = overlayStatuses(model, steps, true)
    expect(done[end.id]?.tone).toBe('ready')
    const open = overlayStatuses(model, steps, false)
    expect(open[end.id]).toBeUndefined()
  })
})

describe('a rejected person step on the diagram', () => {
  it('is not drawn as Done', () => {
    const model = diagramModel(ASKING)
    const steps = [
      stepIn('read', 'succeeded'),
      stepIn('ask', 'succeeded', { output: { approved: false } }),
    ]
    const out = overlayStatuses(model, steps, true)
    const node = model.nodes.find((n) => model.info.get(n.id)?.stepKey === 'ask')
    const status = node ? out[node.id] : undefined
    expect(node?.detail?.startsWith('Waits for ')).toBe(true)
    expect(status?.label).toBe('Rejected')
    expect(notOkAnswer({ approved: true })).toBeNull()
  })

  it('reads Not OK on a step whose buttons say OK and Not OK', () => {
    const model = diagramModel({
      workflow: 'w',
      trigger: { schedule: 'every 3h' },
      do: [
        { read: { agent: 'reviewer', task: 'Read' } },
        { ok_intake: { human: 'dana@example.com', task: 'Decide' } },
      ],
    })
    const steps = [
      stepIn('read', 'succeeded'),
      stepIn('ok_intake', 'succeeded', {
        output: { answer: 'Rejected: Wrong car' },
        answer_schema: FREE_TEXT,
      }),
    ]
    const out = overlayStatuses(model, steps, true)
    const node = model.nodes.find((n) => model.info.get(n.id)?.stepKey === 'ok_intake')
    expect(node ? out[node.id]?.label : undefined).toBe('Not OK')
  })

  it('reads Rejected when the stored answer is Rejected with a note', () => {
    const model = diagramModel({
      workflow: 'w',
      trigger: { schedule: 'every 3h' },
      do: [
        { read: { agent: 'reviewer', task: 'Read' } },
        { approve_draft: { human: 'dana@example.com', task: 'Decide' } },
      ],
    })
    const steps = [
      stepIn('read', 'succeeded'),
      stepIn('approve_draft', 'succeeded', {
        output: { answer: 'Rejected: Too vague' },
        answer_schema: FREE_TEXT,
      }),
    ]
    const out = overlayStatuses(model, steps, true)
    const node = model.nodes.find((n) => model.info.get(n.id)?.stepKey === 'approve_draft')
    expect(node ? out[node.id]?.label : undefined).toBe('Rejected')
  })
})

const FREE_TEXT = {
  type: 'object',
  properties: { answer: { type: 'string' } },
  required: ['answer'],
}

describe('a loop at the very start in By kind', () => {
  const FIRST = {
    workflow: 'w',
    trigger: { schedule: 'every 3h' },
    do: [
      {
        again: {
          for: {
            max_iterations: 3,
            do: [{ art: { call: 'artifact.write' } }, { more: { call: 'agnes.query' } }],
          },
        },
      },
      { fin: { call: 'slack.post_message' } },
    ],
  } as unknown as Definition

  it('sits in the same lane on Design and on the run', () => {
    const design = runLanes({
      mode: 'kind',
      model: diagramModel(FIRST, { edit: true, actions: LONG_ACTIONS }),
      definition: FIRST,
    })
    const run = runLanes({
      mode: 'kind',
      model: diagramModel(FIRST, { openRepeats: true, actions: LONG_ACTIONS }),
      definition: FIRST,
      loops: 'unroll',
    })
    const laneOf = (graph: typeof design, id: string) =>
      graph.nodes.find((node) => node.id === id)?.lane
    for (const id of ['n:again', 'n:art', 'n:more', 'n:fin']) {
      expect(laneOf(design, id)).toBe(laneOf(run, id))
    }
    expect(laneOf(design, 'n:again')).toBe('artifacts')
  })
})
