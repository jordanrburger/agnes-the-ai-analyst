import { describe, expect, it } from 'vitest'
import {
  chipWidth,
  COMPACT_CARD,
  COMPACT_CARD_MAX,
  labelSize,
  spreadLabels,
  type PlacedEdge,
} from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { overlayStatuses } from './RunOverlay'
import { runLanes } from './runLanes'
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

const READS: Definition = {
  workflow: 'w',
  trigger: { schedule: '0 7 * * 1' },
  do: [
    {
      read_data: {
        title: 'Read the finance data',
        fork: {
          costs: { call: 'agnes.query', input: { sql: 'select 1' } },
          sales: { call: 'agnes.query', input: { sql: 'select 2' } },
        },
      },
    },
    { brief: { agent: 'default', task: 'Write the brief' } },
  ],
}

describe('a group right after the start', () => {
  const model = diagramModel(READS)
  const laneOf = (out: ReturnType<typeof runLanes>, id: string) =>
    out.nodes.find((node) => node.id === id)?.lane

  it('keeps the start in the same lane on a run someone started as on Design', () => {
    const viewer = { name: 'Dana', email: 'dana@example.com' }
    const run = runLanes({
      mode: 'who',
      model,
      definition: READS,
      steps: [step('read_data')],
      starter: 'Dana',
      viewer,
    })
    const design = runLanes({ mode: 'who', model, definition: READS, viewer, design: true })
    expect(laneOf(run, 'n:~trigger')).toBe(laneOf(design, 'n:~trigger'))
    expect(laneOf(run, 'n:costs')).toBe('built-in')
    expect(laneOf(design, 'n:costs')).toBe('built-in')
  })

  it('names an agent lane the same on Design and on a run', () => {
    const names = new Map([['default', 'Default']])
    const design = runLanes({
      mode: 'who',
      model,
      definition: READS,
      design: true,
      agentNames: names,
    })
    const brief = step('brief')
    const run = runLanes({
      mode: 'who',
      model,
      definition: READS,
      steps: [brief],
      agentRuns: {
        [brief.id]: { agent_name: 'Default', agent_slug: 'default' } as never,
      },
    })
    const label = (out: ReturnType<typeof runLanes>) =>
      out.lanes.find((lane) => lane.id === laneOf(out, 'n:brief'))?.label
    expect(label(design)).toBe('Default')
    expect(label(run)).toBe('Default')
    expect(laneOf(design, 'n:brief')).toBe(laneOf(run, 'n:brief'))
  })
})

const LAST_DECISION: Definition = {
  workflow: 'w',
  trigger: { manual: true },
  do: [
    {
      route: {
        switch: [
          { when: true, do: [{ stage: { call: 'agnes.query', input: { sql: 'select 1' } } }] },
          { default: [{ log: { agent: 'reviewer' } }] },
        ],
      },
    },
  ],
}

describe('the point after the last decision of a finished run', () => {
  const model = diagramModel(LAST_DECISION)
  const steps = () => [step('route', { decision: { case: 0 } }), step('stage')]

  it('reads Done in By who and in No lanes', () => {
    for (const mode of ['who', 'none'] as const) {
      const ran = steps()
      const graph = runLanes({
        mode,
        model,
        definition: LAST_DECISION,
        steps: ran,
        loops: 'unroll',
      })
      const drawing = unrollRun({ model, graph, steps: ran })
      const done = overlayStatuses(drawing.model, drawing.steps, true)
      expect(done['n:route~after']).toMatchObject({ finished: true })
    }
  })

  it('reads Done through a branch frame when the steps are drawn inside it', () => {
    const ran = steps()
    expect(overlayStatuses(model, ran, true)['n:route~after']).toMatchObject({ finished: true })
  })

  it('stays unmarked while the step before it has not finished', () => {
    const ran = [step('route', { decision: { case: 0 } }), step('stage', { state: 'running' })]
    expect(overlayStatuses(model, ran, false)['n:route~after']).toBeUndefined()
  })
})

describe('compact cards', () => {
  it('grow with their title up to a limit', () => {
    expect(chipWidth('Read')).toBe(COMPACT_CARD[0])
    const grown = chipWidth('Three finance checks in parallel')
    expect(grown).toBeGreaterThan(COMPACT_CARD[0])
    expect(grown).toBeLessThanOrEqual(COMPACT_CARD_MAX)
    expect(chipWidth('x'.repeat(200))).toBe(COMPACT_CARD_MAX)
  })
})

describe('edge labels', () => {
  it('move apart when two would sit on top of each other', () => {
    const edge = (id: string, label: string, x: number): PlacedEdge => ({
      id,
      from: 'a',
      to: id,
      label,
      title: label,
      points: [
        { x, y: 200 },
        { x, y: 300 },
      ],
      labelAt: { x, y: 228 },
    })
    const out = spreadLabels(
      [edge('one', 'Find part: needs question', 199), edge('two', 'otherwise', 303)],
      [],
    )
    const [one, two] = out
    const box = (e: PlacedEdge) => {
      const [width, height] = labelSize(e.label ?? '')
      const at = e.labelAt!
      return {
        l: at.x - width / 2,
        r: at.x + width / 2,
        t: at.y - height / 2,
        b: at.y + height / 2,
      }
    }
    const a = box(one!)
    const b = box(two!)
    const overlap = a.l < b.r && b.l < a.r && a.t < b.b && b.t < a.b
    expect(overlap).toBe(false)
    expect(two!.labelAt!.x).toBe(303)
  })
})
