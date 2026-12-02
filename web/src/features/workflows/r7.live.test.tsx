import { describe, expect, it } from 'vitest'
import { frameHeight, LANE_MIN_FRAME, laneZoom, LANE_MIN_ZOOM } from '../../patterns/flowLayout'
import type { FlowLayout } from '../../patterns/flowLayout'
import { resultLine } from './passes'
import { rememberRun, runToShow } from './runPick'
import { pathFacts, plainRunError, rerunProblemText } from './runs'
import { drawableEdges, type FlowEdgeSpec, type FlowNodeSpec } from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { runLanes, type LaneMode } from './runLanes'
import { unrollRun } from './runUnroll'
import type { Definition, RunStep } from './types'

let clock = 0
const step = (step_path: string, extra: Partial<RunStep> = {}): RunStep => {
  clock += 1
  const at = new Date(Date.UTC(2026, 11, 1, 9, 0, clock)).toISOString()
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

describe('layout guard', () => {
  const card = (id: string, extra: Partial<FlowNodeSpec> = {}): FlowNodeSpec => ({
    id,
    shape: 'card',
    tone: 'flow',
    glyph: 'action',
    title: id,
    ...extra,
  })
  it('drops an edge that leaves a join the run did not draw and keeps the others in place', () => {
    const nodes = [card('n:ambiguous'), card('n:fin')]
    const edges: FlowEdgeSpec[] = [
      { from: 'n:ambiguous', to: 'n:fin' },
      { from: 'n:ambiguous~after', to: 'n:fin' },
    ]
    const { kept, keptAt, dropped } = drawableEdges(nodes, edges)
    expect(kept).toEqual([edges[0]])
    expect(keptAt).toEqual([0])
    expect(dropped).toEqual([edges[1]])
  })
  it('drops an edge to a node whose parent is not a drawn group', () => {
    const nodes = [card('a'), card('b', { parent: 'gone' })]
    expect(drawableEdges(nodes, [{ from: 'a', to: 'b' }]).dropped).toHaveLength(1)
  })
})

describe('round 7 behaviour', () => {
  it('keeps lane cards readable and the canvas tall enough for its zoom controls', () => {
    const wide = { width: 4000, height: 108, lanes: [] } as unknown as FlowLayout
    expect(laneZoom(wide, 900)).toBe(LANE_MIN_ZOOM)
    expect(LANE_MIN_ZOOM).toBeGreaterThanOrEqual(0.85)
    expect(frameHeight(wide, 900, false, true)).toBeGreaterThanOrEqual(LANE_MIN_FRAME)
  })

  it('shows the run you looked at last before the one that waits', () => {
    const runs = [
      { id: 'w', state: 'waiting_for_approval', mode: 'live', created_at: '2026-12-01T10:00:00Z' },
      { id: 'seen', state: 'succeeded', mode: 'live', created_at: '2026-12-01T09:00:00Z' },
    ] as never
    expect(runToShow('wf-r7', runs, 'w')).toBe('w')
    rememberRun('wf-r7', 'seen')
    expect(runToShow('wf-r7', runs, 'w')).toBe('seen')
  })

  it('says a session cap in plain words with a next step', () => {
    const text = plainRunError(
      'step read_ticket: concurrency_cap: user a@b.c has 3 active sessions; cap = 3',
    )
    expect(text).toBe('Too many of your sessions were running at once. Try again in a moment.')
  })

  it('says why running again is not offered when no version is active', () => {
    const problem = { code: 'version_changed', message: 'x' }
    expect(rerunProblemText(problem, { active: false, paused: true })).toMatch(/paused/)
    expect(rerunProblemText(problem, { active: false, paused: false })).toMatch(
      /No version is active/,
    )
    expect(rerunProblemText(problem, { active: true, paused: false })).toMatch(
      /Replay it as a test run/,
    )
  })

  it('lists the steps a test run covered in definition order', () => {
    const facts = pathFacts(
      {
        mode: 'test',
        exercised: ['c', 'a', 'b'],
        not_exercised: [],
        simulated_writes: [],
        seeded: [],
        deduped: [],
      } as never,
      new Map([['a', 'First']]),
      ['a', 'b', 'c'],
    )
    expect(facts[0]?.value).toBe('First, B, C')
  })

  it('never reads a machine version number as the result of a step', () => {
    const line = resultLine(step('save', { output: { version: 0 } }))
    expect(line).not.toMatch(/version/i)
  })
})
