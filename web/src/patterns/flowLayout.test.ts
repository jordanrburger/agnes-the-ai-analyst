import { describe, expect, it } from 'vitest'
import {
  CYCLE_EDGES,
  CYCLE_NODES,
  EDGES,
  FANOUT_EDGES,
  FANOUT_NODES,
  LANED_NODES,
  LANES,
  NESTED_EDGES,
  NESTED_NODES,
  NODES,
  PARALLEL_EDGES,
  PARALLEL_NODES,
  SIBLING_EDGES,
  SIBLING_NODES,
  SPLIT_EDGES,
  SPLIT_NODES,
  SWITCH_EDGES,
  SWITCH_NODES,
  TERMINAL_FORK_EDGES,
  TERMINAL_FORK_NODES,
} from './fixtures/flow'
import {
  absolutize,
  buildElkGraph,
  captionFor,
  edgeTitles,
  labelOnPath,
  labelSize,
  layoutKey,
  marksStatus,
  narrowViewport,
  narrowZoom,
  nextVertical,
  nodeSize,
  occupiedLanes,
  orthogonal,
  placeLanes,
  readElkResult,
  roundedPath,
  type FlowEdgeSpec,
  type FlowLayout,
  type FlowNodeSpec,
  type PlacedNode,
  type Point,
} from './flowLayout'

const card = (id: string, extra: Partial<FlowNodeSpec> = {}): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'agent',
  glyph: 'agent',
  title: id,
  ...extra,
})

describe('nodeSize', () => {
  it('makes a card tall enough for its kind line, two title lines and its detail', () => {
    const card = { shape: 'card' as const }
    expect(nodeSize(card, false)[1]).toBe(58)
    expect(nodeSize({ ...card, kindLabel: 'Agnes data' }, false)[1]).toBe(75)
    expect(nodeSize({ ...card, lane: 'actions', detail: 'Run a fixed query' }, true)[1]).toBe(92)
  })
})

describe('nextVertical', () => {
  it('keeps a diagram with lanes in a row until it is three times wider than the screen', () => {
    expect(nextVertical(false, 1600, 4000, true)).toBe(false)
    expect(nextVertical(false, 1600, 6000, true)).toBe(true)
    expect(nextVertical(true, 1600, 5000, true)).toBe(true)
    expect(nextVertical(true, 1600, 4200, true)).toBe(false)
    expect(nextVertical(true, 1600, null, true)).toBe(false)
    expect(nextVertical(false, 500, 400, true)).toBe(true)
  })

  it('always stacks on a narrow screen', () => {
    expect(nextVertical(false, 500, 400)).toBe(true)
    expect(nextVertical(true, 500, null)).toBe(true)
  })

  it('tries a row first when it does not know the row width', () => {
    expect(nextVertical(true, 1000, null)).toBe(false)
  })

  it('stacks only when the row would shrink below 0.72 and goes back to a row above 0.9', () => {
    expect(nextVertical(false, 700, 1000)).toBe(true)
    expect(nextVertical(false, 760, 1000)).toBe(false)
    expect(nextVertical(true, 800, 1000)).toBe(true)
    expect(nextVertical(true, 950, 1000)).toBe(false)
  })
})

describe('buildElkGraph', () => {
  const nodes = [
    card('a'),
    card('fan', { shape: 'group' }),
    card('left', { parent: 'fan' }),
    card('empty', { shape: 'group' }),
  ]
  const edges: FlowEdgeSpec[] = [
    { from: 'a', to: 'fan', label: 'when done' },
    { from: 'fan', to: 'empty' },
  ]

  it('nests a group around its steps and gives an empty group a size', () => {
    const graph = buildElkGraph(nodes, edges, false, false)
    const fan = graph.children!.find((n) => n.id === 'fan')!
    expect(fan.children!.map((n) => n.id)).toEqual(['left'])
    expect(fan.layoutOptions?.['elk.padding']).toContain('top=')
    const empty = graph.children!.find((n) => n.id === 'empty')!
    expect(empty.width).toBeGreaterThan(0)
    expect(empty.children).toBeUndefined()
  })

  it('lays out down when stacked and right in a row, with the edge label measured', () => {
    expect(buildElkGraph(nodes, edges, true, true).layoutOptions?.['elk.direction']).toBe('DOWN')
    const row = buildElkGraph(nodes, edges, false, false)
    expect(row.layoutOptions?.['elk.direction']).toBe('RIGHT')
    expect(row.edges![0]!.labels![0]!.width).toBeGreaterThan(0)
    expect(row.edges![1]!.labels).toEqual([])
  })
})

describe('narrow screens', () => {
  const nodes = [card('fan', { shape: 'group', branches: true }), card('left', { parent: 'fan' })]
  const edges: FlowEdgeSpec[] = [{ from: 'fan', to: 'out', label: 'x'.repeat(80) }]

  it('chains the branches of a parallel group so they stack, and shortens branch labels', () => {
    const two = [...nodes, card('right', { parent: 'fan' }), card('out')]
    const narrow = buildElkGraph(two, edges, true, true)
    expect(narrow.edges!.map((e) => [e.sources[0], e.targets[0]])).toContainEqual(['left', 'right'])
    expect(narrow.edges![0]!.labels![0]!.text).toHaveLength(26)
    const wide = buildElkGraph(two, edges, true, false)
    expect(wide.edges).toHaveLength(1)
    expect(wide.edges![0]!.labels![0]!.text).toHaveLength(64)
  })
})

describe('readElkResult', () => {
  it('keeps the routed line only for steps on the same level', () => {
    const nodes = [card('a'), card('fan', { shape: 'group' }), card('left', { parent: 'fan' })]
    const edges: FlowEdgeSpec[] = [
      { from: 'a', to: 'fan' },
      { from: 'a', to: 'left' },
    ]
    const section = {
      id: 's',
      startPoint: { x: 0, y: 0 },
      endPoint: { x: 10, y: 0 },
    }
    const layout = readElkResult(
      {
        id: 'root',
        width: 300,
        height: 100,
        children: [
          { id: 'a', x: 0, y: 0, width: 10, height: 10 },
          {
            id: 'fan',
            x: 50,
            y: 0,
            width: 100,
            height: 100,
            children: [{ id: 'left', x: 5, y: 5 }],
          },
        ],
        edges: [
          { id: 'e0', sources: ['a'], targets: ['fan'], sections: [section] },
          { id: 'e1', sources: ['a'], targets: ['left'], sections: [section] },
        ],
      },
      nodes,
      edges,
      false,
      false,
    )
    expect(layout.edges[0]!.points).toHaveLength(2)
    expect(layout.edges[1]!.points).toEqual([])
    expect(layout.nodes.find((n) => n.id === 'left')).toMatchObject({ parent: 'fan', group: false })
    expect(layout.nodes.find((n) => n.id === 'fan')?.group).toBe(true)
  })
})

describe('roundedPath', () => {
  it('rounds the bends and stays on the line elsewhere', () => {
    const path = roundedPath([
      { x: 0, y: 0 },
      { x: 50, y: 0 },
      { x: 50, y: 40 },
    ])
    expect(path).toBe('M0,0 L40,0 Q50,0 50,10 L50,40')
    expect(roundedPath([])).toBe('')
  })
})

describe('orthogonal and labelOnPath', () => {
  it('turns a slanted segment into right angles and keeps straight ones', () => {
    expect(
      orthogonal(
        [
          { x: 0, y: 0 },
          { x: 10, y: 40 },
        ],
        true,
      ),
    ).toEqual([
      { x: 0, y: 0 },
      { x: 0, y: 20 },
      { x: 10, y: 20 },
      { x: 10, y: 40 },
    ])
    expect(
      orthogonal(
        [
          { x: 0, y: 0 },
          { x: 40, y: 10 },
        ],
        false,
      ),
    ).toEqual([
      { x: 0, y: 0 },
      { x: 20, y: 0 },
      { x: 20, y: 10 },
      { x: 40, y: 10 },
    ])
    const straight = [
      { x: 0, y: 0 },
      { x: 0, y: 30 },
    ]
    expect(orthogonal(straight, true)).toEqual(straight)
  })

  it('puts the label in the middle of the longest segment of its line', () => {
    expect(
      labelOnPath([
        { x: 0, y: 0 },
        { x: 0, y: 10 },
        { x: 100, y: 10 },
        { x: 100, y: 30 },
      ]),
    ).toEqual({ x: 50, y: 10 })
  })

  it('keeps the label of a long straight line near its start, clear of what lies further down', () => {
    expect(
      labelOnPath([
        { x: 5, y: 0 },
        { x: 5, y: 200 },
      ]),
    ).toEqual({ x: 5, y: 28 })
  })
})

describe('narrowZoom', () => {
  it('fits a narrow diagram but never goes below a readable zoom', () => {
    expect(narrowZoom(390, 300)).toBe(1)
    expect(narrowZoom(390, 400)).toBeCloseTo(0.915, 2)
    expect(narrowZoom(390, 900)).toBe(0.85)
  })
})

describe('marksStatus', () => {
  it('marks only what needs attention', () => {
    expect(marksStatus({ tone: 'stopped', label: 'Finished', finished: true })).toBe(false)
    expect(marksStatus({ tone: 'stopped', label: 'Stopped', skipped: true })).toBe(false)
    expect(marksStatus({ tone: 'failed', label: 'Failed' })).toBe(true)
    expect(marksStatus({ tone: 'needs-you', label: 'Needs you' })).toBe(true)
    expect(marksStatus({ tone: 'running', label: 'Running' })).toBe(true)
  })
})

describe('narrowViewport', () => {
  const placed = (id: string, x: number) => ({ id, x, y: 0, width: 200, height: 74, group: false })
  const layout = (width: number) => ({
    nodes: [placed('start', 300), placed('left', 0), placed('right', 340)],
    edges: [],
    width,
    height: 400,
    vertical: true,
  })

  it('keeps the first node fully inside the frame when the diagram is wider than the screen', () => {
    const view = narrowViewport(layout(600), 350, 'start')
    expect(view.zoom).toBe(0.85)
    expect(view.x + 300 * view.zoom).toBeGreaterThanOrEqual(12)
    expect(view.x + 500 * view.zoom).toBeLessThanOrEqual(350 - 12)
  })

  it('centres a diagram that fits', () => {
    const view = narrowViewport(layout(200), 390, 'start')
    expect(view.x).toBeCloseTo((390 - 200) / 2, 5)
  })
})

function elkLike(nodes: readonly FlowNodeSpec[], vertical = false): FlowLayout {
  const placed: PlacedNode[] = nodes.map((spec, index) => {
    const [width, height] = nodeSize(spec, false)
    const parent = spec.parent
    return {
      id: spec.id,
      x: parent ? 16 : index * 20,
      y: parent ? 38 + index * 12 : index * 30,
      width: spec.shape === 'group' ? 240 : width,
      height: spec.shape === 'group' ? 160 : height,
      parent,
      group: spec.shape === 'group',
    }
  })
  return { nodes: placed, edges: [], width: 900, height: 300, vertical }
}

interface Segment {
  edge: string
  a: Point
  b: Point
}

function segmentsOf(layout: FlowLayout): Segment[] {
  return layout.edges.flatMap((edge) =>
    edge.points.slice(1).map((b, i) => ({ edge: edge.id, a: edge.points[i] as Point, b })),
  )
}

function crosses(segment: Segment, node: PlacedNode): boolean {
  const x1 = Math.min(segment.a.x, segment.b.x)
  const x2 = Math.max(segment.a.x, segment.b.x)
  const y1 = Math.min(segment.a.y, segment.b.y)
  const y2 = Math.max(segment.a.y, segment.b.y)
  return x1 < node.x + node.width && x2 > node.x && y1 < node.y + node.height && y2 > node.y
}

describe('absolutize', () => {
  it('turns coordinates relative to a parent into absolute ones, through nested parents', () => {
    const out = absolutize([
      { id: 'outer', x: 100, y: 50, width: 400, height: 300, group: true },
      { id: 'inner', x: 20, y: 30, width: 200, height: 100, parent: 'outer', group: true },
      { id: 'leaf', x: 5, y: 6, width: 10, height: 10, parent: 'inner', group: false },
    ])
    expect(out.map((n) => [n.id, n.x, n.y])).toEqual([
      ['outer', 100, 50],
      ['inner', 120, 80],
      ['leaf', 125, 86],
    ])
  })
})

describe('captions and metadata', () => {
  it('names the lane after the kind unless it only repeats it', () => {
    expect(captionFor('Agent', 'Agents')).toBe('Agent')
    expect(captionFor('Slack', 'Actions')).toBe('Slack · Actions')
    expect(captionFor(undefined, 'Checks')).toBe('Checks')
    expect(captionFor('Check', undefined)).toBe('Check')
  })

  it('re-lays out when a geometry input changes and not when only a tooltip does', () => {
    const grouped = NODES.map((n) => (n.id === 'fan' ? { ...n, branches: true } : n))
    expect(layoutKey(grouped, EDGES, LANES)).not.toBe(layoutKey(NODES, EDGES, LANES))
    const renamed = LANES.map((l) => ({ ...l, label: `${l.label}!` }))
    expect(layoutKey(NODES, EDGES, renamed)).not.toBe(layoutKey(NODES, EDGES, LANES))
    const retitled = EDGES.map((e) => ({ ...e, title: 'another expression' }))
    expect(layoutKey(NODES, retitled, LANES)).toBe(layoutKey(NODES, EDGES, LANES))
    expect(edgeTitles(retitled).get('e0')).toBe('another expression')
  })
})

describe('layout without lanes', () => {
  it('returns the layout it was given, untouched, when there are no lanes, no occupied lane or a stacked layout', () => {
    const base = elkLike(NODES)
    expect(placeLanes(base, NODES, EDGES, undefined)).toBe(base)
    expect(placeLanes(base, NODES, EDGES, [])).toBe(base)
    expect(placeLanes(base, NODES, EDGES, LANES)).toBe(base)
    expect('lanes' in base).toBe(false)
    const stacked = elkLike(LANED_NODES, true)
    expect(placeLanes(stacked, LANED_NODES, EDGES, LANES)).toBe(stacked)
  })

  it('keeps a layout key when a run overlay adds to a detail, and changes it when a card gains one', () => {
    const noted = LANED_NODES.map((n) =>
      n.detail ? { ...n, detail: `${n.detail} · ran 2 times` } : n,
    )
    expect(layoutKey(noted, EDGES, LANES)).toBe(layoutKey(LANED_NODES, EDGES, LANES))
    const gained = LANED_NODES.map((n) => (n.id === 'start' ? { ...n, detail: 'ran 2 times' } : n))
    expect(layoutKey(gained, EDGES, LANES)).not.toBe(layoutKey(LANED_NODES, EDGES, LANES))
  })
})

describe('placeLanes', () => {
  const placed = placeLanes(elkLike(LANED_NODES), LANED_NODES, EDGES, LANES)
  const at = (id: string) => placed.nodes.find((n) => n.id === id) as PlacedNode

  it('draws the occupied lanes top to bottom and puts every card inside its own band', () => {
    expect(placed.lanes?.map((l) => l.label)).toEqual(['People', 'Agents', 'Checks', 'Actions'])
    const bands = placed.lanes ?? []
    bands.forEach((band, i) => {
      if (i > 0)
        expect(band.y).toBeGreaterThanOrEqual(
          (bands[i - 1] as { y: number; height: number }).y +
            (bands[i - 1] as { height: number }).height,
        )
    })
    for (const spec of LANED_NODES.filter((n) => n.lane)) {
      const band = bands.find((b) => b.id === spec.lane)!
      const card = at(spec.id)
      expect(card.y).toBeGreaterThanOrEqual(band.y)
      expect(card.y + card.height).toBeLessThanOrEqual(band.y + band.height)
    }
    expect(placed.height).toBeGreaterThanOrEqual(4 * 92)
  })

  it('hides a lane nobody uses and keeps the order the lanes were given in', () => {
    const only = LANED_NODES.filter((n) => n.lane !== 'checks' && n.id !== 'decide')
    const out = placeLanes(elkLike(only), only, [], LANES)
    expect(out.lanes?.map((l) => l.id)).toEqual(['people', 'agents', 'actions'])
  })

  it('draws no bands when only one lane is occupied', () => {
    const single = [card('a', { lane: 'people' }), card('b', { lane: 'people' })]
    const base = elkLike(single)
    expect(placeLanes(base, single, [{ from: 'a', to: 'b' }], LANES)).toBe(base)
  })

  it('leaves a decision with two branches from its top and bottom edges', () => {
    const nodes: FlowNodeSpec[] = [
      card('d', { lane: 'checks', shape: 'pill', glyph: 'decision' }),
      card('up', { lane: 'agents' }),
      card('down', { lane: 'actions' }),
    ]
    const edges: FlowEdgeSpec[] = [
      { from: 'd', to: 'up', label: 'yes' },
      { from: 'd', to: 'down', label: 'otherwise' },
    ]
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const d = layout.nodes.find((n) => n.id === 'd') as PlacedNode
    const start = (to: string) => layout.edges.find((e) => e.to === to)!.points[0] as Point
    expect(start('up').y).toBeCloseTo(d.y)
    expect(start('down').y).toBeCloseTo(d.y + d.height)
  })

  it('keeps a decision branch on its right side when another card is within reach above or below', () => {
    const nodes: FlowNodeSpec[] = [
      card('d1', { lane: 'checks', shape: 'pill', glyph: 'decision' }),
      card('d2', { lane: 'checks', shape: 'pill', glyph: 'decision' }),
      card('u', { lane: 'agents' }),
      card('v', { lane: 'actions' }),
    ]
    const edges: FlowEdgeSpec[] = [
      { from: 'd1', to: 'u', label: 'a' },
      { from: 'd1', to: 'v' },
      { from: 'd2', to: 'u' },
      { from: 'd2', to: 'v' },
    ]
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const cards = layout.nodes.filter((n) => !n.anchor)
    for (const edge of layout.edges) {
      const source = cards.find((n) => n.id === edge.from) as PlacedNode
      const first = edge.points[0] as Point
      const others = cards.filter((n) => n.id !== source.id)
      const above = first.y === source.y
      const below = first.y === source.y + source.height
      if (above || below) {
        const reach = 34
        const lo = above ? source.y - reach : source.y + source.height
        for (const other of others)
          expect(
            other.x >= source.x + source.width ||
              other.x + other.width <= source.x ||
              other.y >= lo + reach ||
              other.y + other.height <= lo,
            `${edge.id} leaves ${above ? 'top' : 'bottom'} next to ${other.id}`,
          ).toBe(true)
      }
    }
  })

  it('counts only lanes holding a step when deciding on bands', () => {
    const one = [card('a', { lane: 'people' }), card('b', { lane: 'people' })]
    const two = [card('a', { lane: 'people' }), card('b', { lane: 'agents' })]
    const grouped = [card('a', { lane: 'people' }), card('g', { lane: 'agents', shape: 'group' })]
    expect(occupiedLanes(one, LANES).size).toBe(1)
    expect(occupiedLanes(two, LANES).size).toBe(2)
    expect(occupiedLanes(grouped, LANES).size).toBe(1)
    expect(occupiedLanes(two, undefined).size).toBe(0)
  })

  it('keys the layout on the glyph', () => {
    const plain = [card('a'), card('b')]
    const decision = [card('a', { glyph: 'decision' }), card('b')]
    expect(layoutKey(decision, [], undefined)).not.toBe(layoutKey(plain, [], undefined))
  })

  it('keeps neutral nodes off every lane id, between the bands and clear of other cards', () => {
    const cards = placed.nodes.filter((n) => !n.anchor)
    for (const id of ['start', 'end']) {
      const node = at(id)
      expect(node.lane, id).toBeUndefined()
      const centre = node.y + node.height / 2
      expect(centre).toBeGreaterThan((placed.lanes ?? [])[0]!.y)
      expect(centre).toBeLessThan(placed.height)
      for (const other of cards.filter((c) => c.id !== id)) {
        const apart =
          node.x + node.width <= other.x ||
          other.x + other.width <= node.x ||
          node.y + node.height <= other.y ||
          other.y + other.height <= node.y
        expect(apart, `${id} against ${other.id}`).toBe(true)
      }
    }
    expect(at('read').x).toBeGreaterThan(at('start').x + at('start').width)
  })

  it('keeps neutral nodes outside every band rectangle', () => {
    for (const id of ['start', 'end']) {
      const node = at(id)
      for (const band of placed.lanes ?? []) {
        const hit = node.y < band.y + band.height && node.y + node.height > band.y
        expect(hit, `${id} inside ${band.id}`).toBe(false)
      }
    }
  })

  it('gives a step without a lane inside a group the first lane of its members', () => {
    const nodes: FlowNodeSpec[] = [
      card('x', { lane: 'people' }),
      card('g', { shape: 'group' }),
      card('m', { lane: 'agents', parent: 'g' }),
      card('n', { parent: 'g' }),
    ]
    const layout = placeLanes(elkLike(nodes), nodes, [{ from: 'x', to: 'g' }], LANES)
    const n = layout.nodes.find((c) => c.id === 'n') as PlacedNode
    const bracket = (layout.brackets ?? []).find((b) => b.group === 'g')!
    expect(n.lane).toBe('agents')
    expect(n.y).toBeGreaterThan(bracket.y)
    expect(n.y + n.height).toBeLessThan(bracket.y + bracket.height)
  })

  it('treats an unknown lane id as neutral', () => {
    const odd = LANED_NODES.map((n) => (n.id === 'read' ? { ...n, lane: 'nope' } : n))
    const out = placeLanes(elkLike(odd), odd, EDGES, LANES)
    expect(out.nodes.find((n) => n.id === 'read')?.lane).toBeUndefined()
  })

  const fixtures: [string, FlowNodeSpec[], typeof EDGES][] = [
    ['the story diagram', LANED_NODES, EDGES],
    ['a fork whose branches land in different lanes, and a loop', SPLIT_NODES, SPLIT_EDGES],
    ['a group inside a group', NESTED_NODES, NESTED_EDGES],
    ['two sibling groups in one lane', SIBLING_NODES, SIBLING_EDGES],
    ['two edges between the same steps', PARALLEL_NODES, PARALLEL_EDGES],
    ['a group whose steps form a cycle', CYCLE_NODES, CYCLE_EDGES],
    ['a six-case switch', SWITCH_NODES, SWITCH_EDGES],
    ['a join with two labelled exits', FANOUT_NODES, FANOUT_EDGES],
  ]

  it.each(fixtures)('routes %s without a line through any card', (_name, nodes, edges) => {
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const cards = layout.nodes.filter((n) => !n.anchor)
    const segments = segmentsOf(layout)
    expect(segments.length).toBeGreaterThan(0)
    for (const segment of segments) {
      expect(segment.a.x === segment.b.x || segment.a.y === segment.b.y).toBe(true)
      for (const card of cards)
        expect(crosses(segment, card), `${segment.edge} through ${card.id}`).toBe(false)
    }
  })

  it.each(fixtures)(
    'ends every edge on its target and starts it on its source in %s',
    (_name, nodes, edges) => {
      const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
      const on = (point: Point, id: string) => {
        const node = layout.nodes.find((n) => n.id === id) as PlacedNode
        return (
          point.x >= node.x - 0.5 &&
          point.x <= node.x + node.width + 0.5 &&
          point.y >= node.y - 0.5 &&
          point.y <= node.y + node.height + 0.5
        )
      }
      for (const edge of layout.edges) {
        expect(on(edge.points[0] as Point, edge.from), `${edge.id} start`).toBe(true)
        expect(on(edge.points[edge.points.length - 1] as Point, edge.to), `${edge.id} end`).toBe(
          true,
        )
      }
    },
  )

  it.each(fixtures)('gives parallel vertical runs in %s their own track', (_name, nodes, edges) => {
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const vertical = segmentsOf(layout).filter((s) => s.a.x === s.b.x && s.a.y !== s.b.y)
    const rails = new Set(layout.nodes.filter((n) => n.anchor).map((n) => n.x + n.width / 2))
    for (const [i, one] of vertical.entries()) {
      for (const two of vertical.slice(i + 1)) {
        if (one.edge === two.edge || one.a.x !== two.a.x || rails.has(one.a.x)) continue
        const overlap =
          Math.min(Math.max(one.a.y, one.b.y), Math.max(two.a.y, two.b.y)) >
          Math.max(Math.min(one.a.y, one.b.y), Math.min(two.a.y, two.b.y))
        expect(overlap, `${one.edge} and ${two.edge} share a track`).toBe(false)
      }
    }
  })

  it.each(fixtures)(
    'keeps every label on a horizontal run of its edge in %s',
    (_name, nodes, edges) => {
      const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
      for (const edge of layout.edges.filter((e) => e.label)) {
        const w = labelSize(edge.label as string)[0]
        const at = edge.labelAt as Point
        const carried = edge.points.slice(1).some((b, i) => {
          const a = edge.points[i] as Point
          return (
            a.y === b.y &&
            a.y === at.y &&
            at.x - w / 2 >= Math.min(a.x, b.x) &&
            at.x + w / 2 <= Math.max(a.x, b.x)
          )
        })
        expect(carried, edge.id).toBe(true)
      }
    },
  )

  it.each(fixtures)('never lets two labels overlap in %s', (_name, nodes, edges) => {
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const rects = layout.edges
      .filter((e) => e.label)
      .map((e) => {
        const w = labelSize(e.label as string)[0]
        const at = e.labelAt as Point
        return { id: e.id, x1: at.x - w / 2, x2: at.x + w / 2, y1: at.y - 10, y2: at.y + 10 }
      })
    for (const [i, one] of rects.entries()) {
      for (const two of rects.slice(i + 1)) {
        const hit = one.x1 < two.x2 && two.x1 < one.x2 && one.y1 < two.y2 && two.y1 < one.y2
        expect(hit, `${one.id} and ${two.id}`).toBe(false)
      }
    }
  })

  it.each(fixtures)(
    'keeps every bracket clear of cards that are not its members in %s',
    (_name, nodes, edges) => {
      const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
      const parentOf = new Map(nodes.map((n) => [n.id, n.parent]))
      const within = (id: string, group: string): boolean => {
        for (let at = parentOf.get(id); at; at = parentOf.get(at)) if (at === group) return true
        return false
      }
      for (const bracket of layout.brackets ?? []) {
        for (const card of layout.nodes.filter((n) => !n.anchor && !within(n.id, bracket.group))) {
          const hit =
            bracket.x < card.x + card.width &&
            bracket.x + bracket.width > card.x &&
            bracket.y < card.y + card.height &&
            bracket.y + bracket.height > card.y
          expect(hit, `${bracket.group} bracket over ${card.id}`).toBe(false)
        }
      }
    },
  )

  it('gives a header row to every level of nesting', () => {
    const layout = placeLanes(elkLike(NESTED_NODES), NESTED_NODES, NESTED_EDGES, LANES)
    const outer = (layout.brackets ?? []).find((b) => b.group === 'outer')!
    const inner = (layout.brackets ?? []).find((b) => b.group === 'inner')!
    const work = layout.nodes.find((n) => n.id === 'work')!
    expect(inner.y - outer.y).toBeGreaterThanOrEqual(40)
    expect(work.y - inner.y).toBeGreaterThanOrEqual(40)
    expect(inner.y + inner.height).toBeLessThan(outer.y + outer.height)
    expect(inner.x).toBeGreaterThan(outer.x)
  })

  it('draws two edges between the same steps on different routes with their own labels', () => {
    const layout = placeLanes(elkLike(PARALLEL_NODES), PARALLEL_NODES, PARALLEL_EDGES, LANES)
    const [one, two] = layout.edges
    expect(JSON.stringify(one!.points)).not.toBe(JSON.stringify(two!.points))
    expect(one!.labelAt).not.toEqual(two!.labelAt)
    expect(Math.abs((one!.labelAt as Point).y - (two!.labelAt as Point).y)).toBeGreaterThanOrEqual(
      20,
    )
  })

  it('still joins the steps of a group that form a cycle', () => {
    const layout = placeLanes(elkLike(CYCLE_NODES), CYCLE_NODES, CYCLE_EDGES, LANES)
    const ends = layout.edges.map((e) => [e.from, e.to])
    expect(ends).toContainEqual(['S:g', 'a'])
    expect(ends).toContainEqual(['b', 'J:g'])
    expect(ends).toContainEqual(['x', 'S:g'])
    expect(ends).toContainEqual(['J:g', 'y'])
  })

  it('joins a group through split and join anchors and keeps one bracket per lane it spans', () => {
    const layout = placeLanes(elkLike(SPLIT_NODES), SPLIT_NODES, SPLIT_EDGES, LANES)
    const ends = layout.edges.map((e) => [e.from, e.to])
    expect(ends).toContainEqual(['plan', 'S:split'])
    expect(ends).toContainEqual(['J:split', 'S:retry'])
    expect(ends).toContainEqual(['S:split', 'ask-owner'])
    expect(ends).toContainEqual(['notify-team', 'J:split'])
    expect(layout.nodes.some((n) => n.id === 'split')).toBe(false)
    const split = (layout.brackets ?? []).filter((b) => b.group === 'split')
    expect(split).toHaveLength(3)
    expect(split.filter((b) => b.head)).toHaveLength(1)
    expect((layout.rails ?? []).filter((r) => r.group === 'split')).toHaveLength(2)
    for (const bracket of split) expect(bracket.width).toBeGreaterThan(8)
  })

  it('runs a terminal fork forward to its join dot and never through the return gutter', () => {
    const layout = placeLanes(
      elkLike(TERMINAL_FORK_NODES),
      TERMINAL_FORK_NODES,
      TERMINAL_FORK_EDGES,
      LANES,
    )
    const bands = layout.lanes ?? []
    const last = bands[bands.length - 1]!
    const floor = last.y + last.height
    for (const edge of layout.edges)
      for (const point of edge.points)
        expect(point.y, `${edge.from} > ${edge.to}`).toBeLessThanOrEqual(floor)
    const joins = layout.edges.filter((e) => e.to === 'J:both')
    expect(joins.map((e) => e.from).sort()).toEqual(['customers', 'invoices'])
    for (const edge of joins)
      edge.points.forEach((point, i) => {
        if (i > 0) expect(point.x).toBeGreaterThanOrEqual(edge.points[i - 1]!.x)
      })
  })

  it('keeps every card in a column to the right of the column of what feeds it', () => {
    const layout = placeLanes(elkLike(SPLIT_NODES), SPLIT_NODES, SPLIT_EDGES, LANES)
    const x = (id: string) => (layout.nodes.find((n) => n.id === id) as PlacedNode).x
    expect(x('plan')).toBeGreaterThan(x('start'))
    expect(x('ask-owner')).toBeGreaterThan(x('plan'))
    expect(x('draft')).toBeGreaterThan(x('notify-team'))
    expect(x('publish')).toBeGreaterThan(x('draft'))
    expect(x('stop')).toBeGreaterThan(x('publish'))
  })

  it('puts a slot in the lane of the step it leads into, between its neighbours, without adding a lane', () => {
    const plus: FlowNodeSpec = {
      id: 'plus',
      shape: 'slot',
      tone: 'flow',
      glyph: 'add',
      title: 'Add a step after “think”',
    }
    const nodes = [
      card('think', { lane: 'agents' }),
      plus,
      card('send', { lane: 'actions', tone: 'action', glyph: 'action' }),
    ]
    const edges = [
      { from: 'think', to: 'plus' },
      { from: 'plus', to: 'send' },
    ]
    const layout = placeLanes(elkLike(nodes), nodes, edges, LANES)
    const node = (id: string) => layout.nodes.find((n) => n.id === id) as PlacedNode
    expect(layout.lanes?.map((l) => l.id)).toEqual(['agents', 'actions'])
    expect(node('plus').lane).toBe('actions')
    expect(node('plus').x).toBeGreaterThan(node('think').x)
    expect(node('send').x).toBeGreaterThan(node('plus').x)
    expect(node('plus').height).toBe(node('send').height)
  })
})
