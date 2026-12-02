import { render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import {
  FIT_FLOOR,
  MAX_FRAME,
  layoutFlow,
  readableFit,
  scrollToShow,
} from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { resultLine } from './passes'
import { StepAnswer } from './RunDetail'
import { runLanes } from './runLanes'
import { WF_ID } from './testing/fixtures'
import { renderAt, stubFetch } from './testing/harness'
import type { Definition, RunStep } from './types'

vi.mock('../../patterns/FlowDiagram', () => ({ FlowDiagram: () => null }))

stubFetch()

describe('Fit on a long workflow', () => {
  it('keeps a readable zoom and starts at the left when the whole diagram does not fit', () => {
    const view = readableFit({ x: 160, y: 0, width: 6000, height: 2600 }, 1000, 400)
    expect(view.zoom).toBeGreaterThanOrEqual(FIT_FLOOR)
    expect(view.x + 160 * view.zoom).toBeGreaterThanOrEqual(0)
    expect(view.x + 160 * view.zoom).toBeLessThanOrEqual(24)
    expect(view.y).toBeGreaterThanOrEqual(0)
  })

  it('fits the whole diagram when that is at least the floor', () => {
    const view = readableFit({ x: 0, y: 0, width: 800, height: 300 }, 1000, 400)
    expect(view.zoom).toBeGreaterThan(0.8)
    expect(view.zoom).toBeLessThanOrEqual(1)
  })

  it('never goes above the default zoom for a long diagram', () => {
    const view = readableFit({ x: 0, y: 0, width: 9000, height: 100 }, 1000, 900)
    expect(view.zoom).toBeLessThanOrEqual(0.85)
    expect(view.zoom).toBeGreaterThanOrEqual(FIT_FLOOR)
  })
})

describe('a card that opens below the fold', () => {
  it('scrolls until its answer buttons are in view', () => {
    const delta = scrollToShow({
      cardTop: 430,
      footerBottom: 1101 + 40,
      viewBottom: 963,
      gap: 24,
      keepTop: 48,
    })
    expect(delta).toBeGreaterThan(0)
    expect(1101 + 40 - delta + 24).toBeLessThanOrEqual(963)
    expect(430 - delta).toBeGreaterThanOrEqual(48)
  })

  it('does not scroll when the footer is already in view', () => {
    expect(
      scrollToShow({ cardTop: 100, footerBottom: 500, viewBottom: 900, gap: 24, keepTop: 48 }),
    ).toBe(0)
  })

  it('keeps the card header on screen when the card is taller than the window', () => {
    const delta = scrollToShow({
      cardTop: 200,
      footerBottom: 2000,
      viewBottom: 900,
      gap: 24,
      keepTop: 48,
    })
    expect(200 - delta).toBeGreaterThanOrEqual(48)
  })
})

const body = (index: number) => ({
  [`s${index}`]: { call: index % 3 === 0 ? 'artifact.write' : 'agnes.query', input: {} },
})

const LONG = {
  workflow: 'long',
  trigger: { schedule: 'every 3h' },
  do: [
    { first: { call: 'agnes.query', input: {} } },
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: Array.from({ length: 21 }, (_, index) => body(index)),
        },
      },
    },
    {
      more: {
        for: { max_iterations: 3, do: Array.from({ length: 6 }, (_, index) => body(100 + index)) },
      },
    },
    { last: { call: 'slack.post_message' } },
  ],
} as unknown as Definition

const ACTIONS = new Map([
  ['agnes.query', { title: 'Query', icon: 'data' }],
  ['artifact.write', { title: 'Write', icon: 'artifact' }],
])

describe('Design without lanes on a long workflow', () => {
  it('wraps into rows that stay within the frame the diagram is drawn in', async () => {
    const model = diagramModel(LONG, { edit: true, actions: ACTIONS })
    const out = runLanes({
      mode: 'none',
      model,
      definition: LONG,
      design: true,
      loops: 'back',
    })
    expect(out.nodes.every((node) => node.parent === undefined || node.parent !== '')).toBe(true)
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, [], true)
    expect(layout.vertical).toBe(false)
    expect(layout.height).toBeLessThan(MAX_FRAME)
  })
})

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
      model: diagramModel(FIRST, { edit: true, actions: ACTIONS }),
      definition: FIRST,
    })
    const run = runLanes({
      mode: 'kind',
      model: diagramModel(FIRST, { openRepeats: true, actions: ACTIONS }),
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

describe('what a step handed over', () => {
  const step = (output: unknown) => ({ output, decision: null }) as unknown as RunStep

  it('reads a simulated approval in button words', () => {
    expect(resultLine(step({ simulated: true, approved: true }))).toBe('Simulated: Approve')
    expect(resultLine(step({ simulated: true, approved: false }))).toBe('Simulated: Reject')
  })

  it('shows an empty agent output field as empty', () => {
    render(
      <StepAnswer
        title="Parts finder"
        rows={[
          { label: 'Supplier', value: '', kind: 'text' },
          { label: 'Catalog page', value: '12', kind: 'text' },
        ]}
      />,
    )
    expect(screen.getByText('empty')).toBeTruthy()
    expect(screen.getByText('12')).toBeTruthy()
  })
})

describe('the bare workflow link while a run waits', () => {
  it('never draws Design before it opens Runs', async () => {
    const designSelected: boolean[] = []
    const watch = new MutationObserver(() => {
      const design = screen.queryByRole('tab', { name: 'Design' })
      designSelected.push(design?.getAttribute('aria-selected') === 'true')
    })
    watch.observe(document.body, { subtree: true, childList: true, attributes: true })
    const view = renderAt(`/workflows/${WF_ID}`)
    await waitFor(() => expect(view.router.state.location.search).toMatchObject({ tab: 'runs' }))
    watch.disconnect()
    expect(designSelected).not.toContain(true)
  })
})
