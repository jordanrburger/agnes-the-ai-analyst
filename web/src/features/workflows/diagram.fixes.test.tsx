import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FlowDiagram } from '../../patterns/FlowDiagram'
import {
  cardSide,
  frameHeight,
  LANE_CONTROLS_FRAME,
  LANE_MIN_FRAME,
  LANE_MIN_ZOOM,
  MAX_FLOW_NODES,
  type FlowLayout,
  type FlowNodeSpec,
} from '../../patterns/flowLayout'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { diagramModel } from './diagram'
import { overlayStatuses, takenWords, tooManyToDraw } from './RunOverlay'
import { runLanes } from './runLanes'
import { sentBackSteps } from './runs'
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

const draw = (definition: Definition, steps: RunStep[]) => {
  const model = diagramModel(definition)
  const graph = runLanes({ mode: 'who', model, definition, steps, loops: 'unroll' })
  return { model, drawing: unrollRun({ model, graph, steps }) }
}

const ids = (nodes: readonly FlowNodeSpec[]) => nodes.map((node) => node.id)

describe('a decision that ended the run', () => {
  const ENDS: Definition = {
    do: [
      {
        route: {
          switch: [
            { when: '${{ inputs.big }}', do: [{ send: { call: 'slack.post_message' } }] },
            { default: 'end' },
          ],
        },
      },
      { last: { agent: 'z' } },
    ],
  }
  const NO_DEFAULT: Definition = {
    do: [
      {
        route: {
          switch: [{ when: '${{ inputs.big }}', do: [{ send: { call: 'slack.post_message' } }] }],
        },
      },
      { last: { agent: 'z' } },
    ],
  }

  it('drops the untaken branch when the default ended the run', () => {
    const { drawing } = draw(ENDS, [step('route', { state: 'succeeded', decision: { case: 1 } })])
    expect(ids(drawing.nodes)).not.toContain('n:send')
    expect(ids(drawing.nodes)).toContain('n:route~end')
  })

  it('drops the untaken branch when no outcome matched', () => {
    const { drawing } = draw(NO_DEFAULT, [
      step('route', { state: 'succeeded', decision: { case: 'none' } }),
    ])
    expect(ids(drawing.nodes)).not.toContain('n:send')
    expect(ids(drawing.nodes)).toContain('n:route~end')
  })

  it('drops the end when the case taken has steps', () => {
    const { drawing } = draw(ENDS, [
      step('route', { state: 'succeeded', decision: { case: 0 } }),
      step('send'),
    ])
    expect(ids(drawing.nodes)).toContain('n:send')
    expect(ids(drawing.nodes)).not.toContain('n:route~end')
  })

  it('keeps every outcome while the decision has not chosen', () => {
    const { drawing } = draw(ENDS, [step('route', { state: 'running' })])
    expect(ids(drawing.nodes)).toEqual(expect.arrayContaining(['n:send', 'n:route~end']))
  })

  it('says on the card which outcome was taken', () => {
    const info = diagramModel(ENDS).info.get('n:route')
    expect(takenWords(info, { state: 'succeeded', decision: { case: 1 } })).toBe('Took: otherwise')
    expect(takenWords(info, { state: 'succeeded', decision: { case: 0 } })).toMatch(/^Took: /)
    expect(
      takenWords(diagramModel(NO_DEFAULT).info.get('n:route'), {
        state: 'succeeded',
        decision: { case: 'none' },
      }),
    ).toBe('No outcome matched, so the run ended here.')
    expect(takenWords(info, { state: 'succeeded', decision: null })).toBeUndefined()
  })
})

describe('a loop with too many rounds to draw', () => {
  const LOOP: Definition = {
    do: [
      {
        each: {
          for: {
            max_iterations: 500,
            do: [{ a: { agent: 'x' } }, { b: { agent: 'y' } }, { c: { agent: 'z' } }],
          },
        },
      },
    ],
  }

  it('is told apart from a run that fits', () => {
    const rounds = (count: number) => [
      step('each'),
      ...Array.from({ length: count }, (_, at) =>
        ['a', 'b', 'c'].map((key) => step(key, { branch: `each[${at}]/`, iteration: at })),
      ).flat(),
    ]
    expect(tooManyToDraw(draw(LOOP, rounds(150)).drawing.nodes)).toBe(true)
    expect(tooManyToDraw(draw(LOOP, rounds(3)).drawing.nodes)).toBe(false)
  })

  it('keeps the lane switch when the diagram is too big to draw', () => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
    const nodes = Array.from({ length: MAX_FLOW_NODES + 1 }, (_, at): FlowNodeSpec => ({
      id: `n${at}`,
      shape: 'card',
      tone: 'action',
      glyph: 'action',
      title: `Step ${at}`,
    }))
    render(
      <FlowDiagram label="Flow" nodes={nodes} edges={[]} legendSlot={<span>Lane switch</span>} />,
    )
    expect(screen.getByText('Lane switch')).toBeTruthy()
    vi.unstubAllGlobals()
  })
})

describe('a wide lane layout', () => {
  it('keeps a readable zoom and a frame tall enough for it', () => {
    const layout = {
      nodes: [],
      edges: [],
      width: 8100,
      height: 162,
      vertical: false,
      wrapped: false,
      lanes: [],
    } as unknown as FlowLayout
    expect(LANE_MIN_ZOOM).toBeGreaterThanOrEqual(0.85)
    expect(frameHeight(layout, 1100, false, true)).toBe(
      Math.max(LANE_MIN_FRAME, LANE_CONTROLS_FRAME, Math.ceil(162 * LANE_MIN_ZOOM)),
    )
  })
})

describe('a step card at a mid-size width', () => {
  it('centres the card when neither edge fits', () => {
    expect(cardSide(300, 384, 700, 440, 16)).toBe('center')
  })

  it('keeps the start and the end when they fit', () => {
    expect(cardSide(20, 104, 1200, 440, 16)).toBe('start')
    expect(cardSide(1000, 1084, 1200, 440, 16)).toBe('end')
  })
})

describe('a rework round that was sent back', () => {
  it('reads Stopped in the diagram, as in the step list', () => {
    const REWORK: Definition = {
      do: [
        {
          fix: {
            rework: {
              max_repeats: 2,
              do: [{ draft: { agent: 'writer' } }, { check: { agent: 'checker' } }],
            },
          },
        },
      ],
    }
    const steps = [
      step('fix', { state: 'running', decision: { iteration: 1, phase: 'body' } }),
      step('draft', { branch: 'fix~0/' }),
      step('check', { branch: 'fix~0/', state: 'rejected' }),
      step('draft', { branch: 'fix~1/', iteration: 1 }),
      step('check', { branch: 'fix~1/', iteration: 1, state: 'running' }),
    ]
    const { drawing } = draw(REWORK, steps)
    const first = drawing.drawnOf.get(steps[2]!.id)!
    const sent = overlayStatuses(drawing.model, drawing.steps, false, [], sentBackSteps(steps))
    expect(sentBackSteps(steps).has(steps[2]!.id)).toBe(true)
    expect(first).toBeDefined()
    expect(sent[first]).toEqual({ tone: 'stopped', label: STATUS_WORDS.stopped })
  })
})
