import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  chipWidth,
  narrowViewport,
  type FlowLayout,
  frameHeight,
  LANE_MIN_FRAME,
  laneZoom,
  LANE_MIN_ZOOM,
  drawableEdges,
  type FlowEdgeSpec,
  type FlowNodeSpec,
  laneRows,
  FIT_FLOOR,
  MAX_FRAME,
  layoutFlow,
  readableFit,
  scrollToShow,
  laneFit,
  LANE_CONTROLS_FRAME,
  MAP_HEIGHT,
  MAP_WIDTH,
  spreadLabels,
  type PlacedEdge,
  type PlacedNode,
  type Point,
} from '../../patterns/flowLayout'
import { runStateOf } from '../../patterns/FlowDiagram'
import { diagramModel } from './diagram'
import type { Definition } from './types'
import { runLanes, inLaneOrder } from './runLanes'
import { descendants, laneGraph, repeats } from './laneGraph'

const css = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8')

const longBody = (index: number) => ({
  [`s${index}`]: { call: index % 3 === 0 ? 'artifact.write' : 'agnes.query', input: {} },
})

const LONG_FLOW = {
  workflow: 'long',
  trigger: { schedule: 'every 3h' },
  do: [
    { first: { call: 'agnes.query', input: {} } },
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: Array.from({ length: 21 }, (_, index) => longBody(index)),
        },
      },
    },
    {
      more: {
        for: {
          max_iterations: 3,
          do: Array.from({ length: 6 }, (_, index) => longBody(100 + index)),
        },
      },
    },
    { last: { call: 'slack.post_message' } },
  ],
} as unknown as Definition

const LONG_ACTIONS = new Map([
  ['agnes.query', { title: 'Query', icon: 'data' }],
  ['artifact.write', { title: 'Write', icon: 'artifact' }],
])

const stepBody = (n: number) => ({ [`s${n}`]: { call: 'agnes.query' } })

const NESTED_LOOPS = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    ...Array.from({ length: 5 }, (_, i) => stepBody(i)),
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: [
            stepBody(10),
            { inner: { for: { max_iterations: 3, do: [stepBody(11), stepBody(12)] } } },
            stepBody(13),
          ],
        },
      },
    },
    {
      fix: {
        rework: {
          max_repeats: 2,
          do: [{ redo: { call: 'agnes.query' } }, { ok: { call: 'agnes.query' } }],
        },
      },
    },
    { last: { call: 'slack.post_message' } },
  ],
} as unknown as Definition

const QUERY_ACTIONS = new Map([['agnes.query', { title: 'Query', icon: 'data' }]])

const queryRun = (from: number, count: number) =>
  Array.from({ length: count }, (_, i) => queryStep(from + i))

const queryStep = (n: number) => ({ [`s${n}`]: { call: 'agnes.query' } })

const LONG_QUERIES = {
  workflow: 'w',
  trigger: { schedule: 'every 3h' },
  do: [
    ...queryRun(0, 7),
    {
      rounds: {
        for: {
          max_iterations: 20,
          do: [
            queryStep(100),
            { inner: { for: { max_iterations: 3, do: [queryStep(101), queryStep(102)] } } },
            queryStep(103),
          ],
        },
      },
    },
    ...queryRun(200, 9),
    {
      fix: {
        rework: {
          max_repeats: 2,
          do: [{ redo: { call: 'agnes.query' } }, { ok: { call: 'agnes.query' } }],
        },
      },
    },
    ...queryRun(300, 9),
  ],
} as unknown as Definition

function block(source: string, selector: string): string {
  const at = source.lastIndexOf(`${selector} {`)
  expect(at).toBeGreaterThanOrEqual(0)
  return source.slice(at, source.indexOf('}', at))
}

const px = (rule: string, property: string): number => {
  const found = new RegExp(`${property}:\\s*(\\d+)px`).exec(rule)
  expect(found).not.toBeNull()
  return Number(found?.[1])
}

const box = (id: string, x: number, y: number, width = 100, height = 40): PlacedNode => ({
  id,
  x,
  y,
  width,
  height,
  group: false,
})

const line = (id: string, from: string, to: string, points: Point[], label?: string): PlacedEdge =>
  ({ id, from, to, label, points, labelAt: points[1] ?? null }) as PlacedEdge

function crosses(edge: PlacedEdge, nodes: readonly PlacedNode[]): string[] {
  const hit = new Set<string>()
  for (let i = 1; i < edge.points.length; i++) {
    const a = edge.points[i - 1] as Point
    const b = edge.points[i] as Point
    const left = Math.min(a.x, b.x)
    const right = Math.max(a.x, b.x)
    const top = Math.min(a.y, b.y)
    const bottom = Math.max(a.y, b.y)
    for (const node of nodes) {
      if (node.group || node.id === edge.from || node.id === edge.to) continue
      if (
        right > node.x + 1 &&
        left < node.x + node.width - 1 &&
        bottom > node.y + 1 &&
        top < node.y + node.height - 1
      )
        hit.add(node.id)
    }
  }
  return [...hit]
}

describe('compact card width', () => {
  it('leaves room for the longest word of the title', () => {
    expect(chipWidth('Summarize')).toBeGreaterThanOrEqual(92)
    expect(chipWidth('Summarize the quarterly report')).toBeLessThanOrEqual(160)
  })
})

describe('a narrow lane diagram', () => {
  it('starts the focused step right of the pinned lane names', () => {
    const layout = {
      width: 1600,
      height: 200,
      labelWidth: 176,
      lanes: [{ id: 'a', y: 0, height: 100 }],
      nodes: [{ id: 'first', x: 176, y: 0, width: 120, height: 40 }],
      edges: [],
    } as unknown as FlowLayout
    const view = narrowViewport(layout, 400, 'first')
    expect(view.x + 176 * view.zoom).toBeGreaterThanOrEqual(12)
  })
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

describe('lane canvas', () => {
  it('keeps lane cards readable and the canvas tall enough for its zoom controls', () => {
    const wide = { width: 4000, height: 108, lanes: [] } as unknown as FlowLayout
    expect(laneZoom(wide, 900)).toBe(LANE_MIN_ZOOM)
    expect(LANE_MIN_ZOOM).toBeGreaterThanOrEqual(0.85)
    expect(frameHeight(wide, 900, false, true)).toBeGreaterThanOrEqual(LANE_MIN_FRAME)
  })
})

describe('steps of one parallel group in lanes', () => {
  const spec = (id: string, lane: string): FlowNodeSpec =>
    ({ id, title: id, shape: 'card', lane, glyph: 'action' }) as unknown as FlowNodeSpec
  const placed = (id: string, x: number, width: number, y: number) => ({
    id,
    x,
    y,
    width,
    height: 40,
    group: false,
  })

  it('share one left edge even when their layer is centred', () => {
    const nodes = [spec('a', 'one'), spec('b', 'two')]
    const row = {
      nodes: [placed('a', 100, 160, 0), placed('b', 120, 120, 50)],
      edges: [],
      width: 400,
      height: 100,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one', 'two'], true)
    const left = (id: string) => out.nodes.find((node) => node.id === id)?.x
    expect(left('a')).toBe(left('b'))
  })

  it('keep the order of the lanes in every lane mode', () => {
    const nodes = [
      { ...spec('x', ''), parent: 'g' },
      { ...spec('y', ''), parent: 'g' },
      spec('z', ''),
    ]
    const out = inLaneOrder(
      nodes,
      new Map([
        ['x', 2],
        ['y', 1],
      ]),
    )
    expect(out.map((node) => node.id)).toEqual(['y', 'x', 'z'])
  })
})

describe('parallel steps in lane rows', () => {
  const spec = (id: string, lane: string): FlowNodeSpec =>
    ({ id, title: id, shape: 'card', lane, glyph: 'action' }) as unknown as FlowNodeSpec
  const placed = (id: string, x: number, width: number, y: number) => ({
    id,
    x,
    y,
    width,
    height: 40,
    group: false,
  })

  it('share one left edge when the layer is not centred on one line', () => {
    const nodes = [spec('a', 'one'), spec('b', 'one'), spec('c', 'two')]
    const row = {
      nodes: [placed('a', 100, 160, 0), placed('b', 130, 100, 50), placed('c', 136, 110, 100)],
      edges: [],
      width: 400,
      height: 150,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one', 'two'], true)
    const left = (id: string) => out.nodes.find((node) => node.id === id)?.x
    expect(left('a')).toBe(left('b'))
    expect(left('a')).toBe(left('c'))
  })

  it('keep the order of the definition inside a lane, whatever the layout put first', () => {
    const nodes = [spec('first', 'one'), spec('second', 'one'), spec('third', 'one')]
    const row = {
      nodes: [
        placed('first', 100, 100, 100),
        placed('second', 100, 100, 0),
        placed('third', 100, 100, 50),
      ],
      edges: [],
      width: 400,
      height: 150,
      vertical: false,
      wrapped: false,
    } as unknown as FlowLayout
    const out = laneRows(row, nodes, [], ['one'], true)
    const top = (id: string) => out.nodes.find((node) => node.id === id)?.y as number
    expect(top('first')).toBeLessThan(top('second'))
    expect(top('second')).toBeLessThan(top('third'))
  })
})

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

describe('Design without lanes on a long workflow', () => {
  it('wraps into rows that stay within the frame the diagram is drawn in', async () => {
    const model = diagramModel(LONG_FLOW, { edit: true, actions: LONG_ACTIONS })
    const out = runLanes({
      mode: 'none',
      model,
      definition: LONG_FLOW,
      design: true,
      loops: 'back',
    })
    expect(out.nodes.every((node) => node.parent === undefined || node.parent !== '')).toBe(true)
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, [], true)
    expect(layout.vertical).toBe(false)
    expect(layout.height).toBeLessThan(MAX_FRAME)
  })
})

describe('Design without lanes', () => {
  it('draws the trigger first and the steps in definition order', async () => {
    const model = diagramModel(NESTED_LOOPS, { edit: true, actions: QUERY_ACTIONS })
    const out = runLanes({
      mode: 'none',
      model,
      definition: NESTED_LOOPS,
      design: true,
      loops: 'back',
    })
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, [], true)
    const roots = layout.nodes
      .filter((n) => n.parent === undefined && n.id.startsWith('n:'))
      .sort((a, b) => a.y - b.y)
    const rows: (typeof roots)[] = []
    for (const node of roots) {
      const row = rows[rows.length - 1]
      if (row && node.y - (row[0] as (typeof roots)[number]).y < 60) row.push(node)
      else rows.push([node])
    }
    const reading = rows.flatMap((row) => row.sort((a, b) => a.x - b.x)).map((n) => n.id)
    expect(reading).toEqual([
      'n:~trigger',
      'n:s0',
      'n:s1',
      'n:s2',
      'n:s3',
      'n:s4',
      'n:rounds',
      'n:s10',
      'n:inner',
      'n:s11',
      'n:s12',
      'n:s13',
      'n:fix',
      'n:redo',
      'n:ok',
      'n:last',
    ])
  })
})

describe('a wrapped No lanes diagram keeps each loop together', () => {
  it('encloses exactly its own body, nested loops and rework included', async () => {
    const model = diagramModel(LONG_QUERIES)
    const out = runLanes({ mode: 'none', model, definition: LONG_QUERIES, loops: 'back' })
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
          fork: { a: queryStep(1).s1, b: queryStep(2).s2, c: queryStep(3).s3, d: queryStep(4).s4 },
        },
      },
      { checks: { fork: { x: queryStep(5).s5, y: queryStep(6).s6, z: queryStep(7).s7 } } },
      queryStep(8),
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

describe('lane canvas', () => {
  it('is tall enough for the zoom column and the minimap with two lanes', () => {
    const layout = { width: 4000, height: 120, lanes: [{}, {}] } as unknown as FlowLayout
    expect(frameHeight(layout, 1100, false, true)).toBeGreaterThanOrEqual(LANE_CONTROLS_FRAME)
  })
})

describe('the lane canvas holds the zoom column and the whole minimap', () => {
  const flow = css('../../patterns/FlowDiagram.css')
  const zoom = block(flow, '.flow-diagram__zoom')
  const button = block(flow, '.flow-diagram__zoom button')
  const map = block(flow, '.flow-diagram__zoom .flow-diagram__minimap')

  it('measures the column from its own CSS', () => {
    const gap = px(zoom, 'gap')
    const padBottom = Number(/padding:\s*0 \d+px calc\((\d+)px/.exec(zoom)?.[1])
    const voice =
      Number(/--voice-mode-room:\s*([\d.]+)rem/.exec(css('../../patterns/patterns.css'))?.[1]) * 16
    const margin = Number(/margin:\s*(\d+)px/.exec(map)?.[1])
    expect(px(map, 'width')).toBe(MAP_WIDTH)
    expect(px(map, 'height')).toBe(MAP_HEIGHT)
    expect(MAP_WIDTH).toBeGreaterThanOrEqual(120)
    expect(MAP_HEIGHT).toBeGreaterThanOrEqual(60)
    expect(map).toMatch(/flex:\s*none/)
    expect(map).toMatch(/box-sizing:\s*border-box/)
    const total = 3 * px(button, 'height') + 3 * gap + margin + MAP_HEIGHT + padBottom + voice
    expect(LANE_CONTROLS_FRAME).toBe(total)
  })
})

describe('a rejected or refused step', () => {
  it('has its own state, apart from stopped', () => {
    expect(runStateOf({ tone: 'stopped', label: 'Refused', rejected: true })).toBe('rejected')
    expect(runStateOf({ tone: 'stopped', label: 'Rejected', rejected: true })).toBe('rejected')
    expect(runStateOf({ tone: 'stopped', label: 'Stopped' })).toBe('stopped')
  })
})

describe('a step that waits for someone else', () => {
  it('has its own state, apart from running and from needs you', () => {
    expect(runStateOf({ tone: 'waiting', label: 'Waiting for Bo Lindqvist' })).toBe('waiting')
    expect(runStateOf({ tone: 'running', label: 'Running' })).toBe('running')
    expect(runStateOf({ tone: 'needs-you', label: 'Needs you' })).toBe('needs')
  })
})

describe('a loop that wraps over several rows', () => {
  const step = (n: number) => ({ [`s${n}`]: { call: 'agnes.query' } })
  const WIDE = {
    workflow: 'w',
    trigger: { schedule: 'every 3h' },
    do: [
      step(0),
      {
        rounds: {
          for: {
            max_iterations: 20,
            do: Array.from({ length: 24 }, (_, i) => step(100 + i)),
          },
        },
      },
      step(900),
    ],
  } as unknown as Definition

  it('draws its repeat line clear of every step', async () => {
    const model = diagramModel(WIDE)
    const out = runLanes({ mode: 'none', model, definition: WIDE, loops: 'back' })
    const layout = await layoutFlow(out.nodes, out.edges, false, false, 900, [], true)
    expect(layout.wrapped).toBe(true)
    const back = layout.edges.filter((edge) => edge.label === 'repeat' && edge.points.length > 1)
    expect(back.length).toBeGreaterThan(0)
    for (const edge of back) expect(crosses(edge, layout.nodes)).toEqual([])
  })
})

describe('decision branch labels', () => {
  it('stay off the other branch lines and off each other', () => {
    const nodes = [box('d', 0, 0), box('a', -60, 120), box('b', 60, 120)]
    const edges = [
      line(
        'e0',
        'd',
        'a',
        [
          { x: 0, y: 40 },
          { x: 0, y: 80 },
          { x: -10, y: 80 },
          { x: -10, y: 120 },
        ],
        'otherwise',
      ),
      line(
        'e1',
        'd',
        'b',
        [
          { x: 30, y: 40 },
          { x: 30, y: 80 },
          { x: 40, y: 80 },
          { x: 40, y: 120 },
        ],
        'Triage ok: pass on',
      ),
    ]
    const placed = spreadLabels(edges, nodes)
    const [one, two] = placed.map((edge) => edge.labelAt as Point)
    expect(
      Math.abs((one as Point).x - (two as Point).x) + Math.abs((one as Point).y - (two as Point).y),
    ).toBeGreaterThan(20)
    for (const [index, edge] of placed.entries()) {
      const other = placed[1 - index] as PlacedEdge
      const at = edge.labelAt as Point
      for (let i = 1; i < other.points.length; i++) {
        const a = other.points[i - 1] as Point
        const b = other.points[i] as Point
        const inside =
          at.x - 20 < Math.max(a.x, b.x) &&
          Math.min(a.x, b.x) < at.x + 20 &&
          at.y - 8 < Math.max(a.y, b.y) &&
          Math.min(a.y, b.y) < at.y + 8
        expect(inside).toBe(false)
      }
    }
  })
})

describe('a parallel group feeding another in lanes', () => {
  const agentStep = (n: number) => ({
    agent: `agent-${n}`,
    task: `Read ${'a long task title '.repeat(n)}`,
  })
  const FORKS = {
    workflow: 'w',
    trigger: { schedule: 'every 3h' },
    do: [
      {
        reads: {
          fork: { a: agentStep(1), b: agentStep(2), c: agentStep(3), d: { call: 'agnes.query' } },
        },
      },
      { checks: { fork: { x: { call: 'agnes.query' }, y: agentStep(1), z: agentStep(2) } } },
      { last: { call: 'agnes.query' } },
    ],
  } as unknown as Definition

  it('wires through the join point without crossing a step', async () => {
    const model = diagramModel(FORKS)
    for (const mode of ['who', 'kind'] as const) {
      const out = runLanes({ mode, model, definition: FORKS })
      const rows = out.lanes.map((lane) => lane.id)
      const layout = await layoutFlow(out.nodes, out.edges, false, false, 1100, rows, true)
      for (const edge of layout.edges) expect(crosses(edge, layout.nodes)).toEqual([])
    }
  })
})

describe('Fit in lane mode', () => {
  it('starts at the top left and keeps a readable zoom for a long strip', () => {
    const view = laneFit({ x: 4, y: 0, width: 5000, height: 120 }, 900, 300)
    expect(view.zoom).toBeGreaterThanOrEqual(0.5)
    expect(view.y).toBe(0)
    expect(view.x + 4 * view.zoom).toBeLessThanOrEqual(16)
  })
})
