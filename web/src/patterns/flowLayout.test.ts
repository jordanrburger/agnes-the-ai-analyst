import { describe, expect, it } from 'vitest'
import { EDGES, LANED_NODES, LANES, NODES, SPLIT_EDGES, SPLIT_NODES } from './fixtures/flow'
import {
  absolutize,
  buildElkGraph,
  labelOnPath,
  layoutKey,
  marksStatus,
  narrowViewport,
  narrowZoom,
  nextVertical,
  nodeSize,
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

describe('nextVertical', () => {
  it('keeps a diagram with lanes in a row on every screen that is not narrow', () => {
    expect(nextVertical(false, 1600, 4000, true)).toBe(false)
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

  it('keeps a layout key that ignores what a run overlay changes', () => {
    const noted = LANED_NODES.map((n) => ({ ...n, detail: `${n.detail ?? ''} · ran 2 times` }))
    expect(layoutKey(noted, EDGES, LANES)).toBe(layoutKey(LANED_NODES, EDGES, LANES))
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
        expect(band.y).toBe(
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

  it('puts the neutral start on the middle lane, in a column of its own', () => {
    const start = at('start')
    const middle = (placed.lanes ?? [])[1] as { y: number; height: number }
    expect(start.y).toBeGreaterThanOrEqual(middle.y)
    expect(start.y + start.height).toBeLessThanOrEqual(middle.y + middle.height)
    expect(at('read').x).toBeGreaterThan(start.x + start.width)
  })

  it('treats an unknown lane id as neutral', () => {
    const odd = LANED_NODES.map((n) => (n.id === 'read' ? { ...n, lane: 'nope' } : n))
    const out = placeLanes(elkLike(odd), odd, EDGES, LANES)
    expect(out.nodes.find((n) => n.id === 'read')?.lane).toBeDefined()
  })

  const fixtures: [string, FlowNodeSpec[], typeof EDGES][] = [
    ['the story diagram', LANED_NODES, EDGES],
    ['a fork whose branches land in different lanes, and a loop', SPLIT_NODES, SPLIT_EDGES],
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

  it('keeps every card in a column to the right of the column of what feeds it', () => {
    const layout = placeLanes(elkLike(SPLIT_NODES), SPLIT_NODES, SPLIT_EDGES, LANES)
    const x = (id: string) => (layout.nodes.find((n) => n.id === id) as PlacedNode).x
    expect(x('plan')).toBeGreaterThan(x('start'))
    expect(x('ask-owner')).toBeGreaterThan(x('plan'))
    expect(x('draft')).toBeGreaterThan(x('notify-team'))
    expect(x('publish')).toBeGreaterThan(x('draft'))
    expect(x('stop')).toBeGreaterThan(x('publish'))
  })
})
