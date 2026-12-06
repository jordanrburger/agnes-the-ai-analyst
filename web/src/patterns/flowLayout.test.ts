import { describe, expect, it } from 'vitest'
import { EDGES, LANED_NODES, NODES } from './fixtures/flow'
import {
  absolutize,
  buildElkGraph,
  dropZones,
  edgeTitles,
  insertPoint,
  labelOnPath,
  labelSize,
  layoutFlow,
  laneRows,
  NARROW_LANE_LABEL,
  layoutKey,
  marksStatus,
  narrowViewport,
  narrowZoom,
  nearestDrop,
  nextVertical,
  nodeSize,
  orthogonal,
  readElkResult,
  roundedPath,
  supportsLaneRows,
  usedLanes,
  foldRows,
  wrapWidth,
  type FlowEdgeSpec,
  type FlowLayout,
  type FlowNodeSpec,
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
    expect(nodeSize({ ...card, kindLabel: 'Slack', detail: 'Run a fixed query' }, true)[1]).toBe(92)
  })
})

describe('nextVertical', () => {
  it('keeps a wrapping diagram in rows however long it is, and stacks it on a narrow screen', () => {
    expect(nextVertical(false, 1600, 6000, true)).toBe(false)
    expect(nextVertical(true, 1600, 6000, true)).toBe(false)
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
    wrapped: false,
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

describe('layout key', () => {
  it('re-lays out when a geometry input changes and not when only a tooltip does', () => {
    const grouped = NODES.map((n) => (n.id === 'fan' ? { ...n, branches: true } : n))
    expect(layoutKey(grouped, EDGES)).not.toBe(layoutKey(NODES, EDGES))
    const retitled = EDGES.map((e) => ({ ...e, title: 'another expression' }))
    expect(layoutKey(NODES, retitled)).toBe(layoutKey(NODES, EDGES))
    expect(edgeTitles(retitled).get('e0')).toBe('another expression')
  })

  it('keeps a layout key when a run overlay adds to a detail, and changes it when a card gains one', () => {
    const noted = LANED_NODES.map((n) =>
      n.detail ? { ...n, detail: `${n.detail} · ran 2 times` } : n,
    )
    expect(layoutKey(noted, EDGES)).toBe(layoutKey(LANED_NODES, EDGES))
    const gained = LANED_NODES.map((n) => (n.id === 'start' ? { ...n, detail: 'ran 2 times' } : n))
    expect(layoutKey(gained, EDGES)).not.toBe(layoutKey(LANED_NODES, EDGES))
  })
})

describe('lanes', () => {
  it('lists the lanes a step is in, in the order they were given', () => {
    const lanes = [
      { id: 'people', label: 'People' },
      { id: 'agents', label: 'Agents' },
      { id: 'checks', label: 'Checks' },
    ]
    const nodes = [
      card('a', { lane: 'agents' }),
      card('b', { lane: 'people' }),
      card('s', { shape: 'slot', lane: 'checks' }),
    ]
    expect(usedLanes(nodes, lanes).map((lane) => lane.id)).toEqual(['people', 'agents'])
    expect(usedLanes(nodes, undefined)).toEqual([])
  })
})

describe('wrapping into rows', () => {
  it('works out the row width from the canvas, in steps so a small resize keeps the layout', () => {
    expect(wrapWidth(1400)).toBe(1216)
    expect(wrapWidth(1430)).toBe(1216)
    expect(wrapWidth(300)).toBe(192)
  })

  it('folds a long chain into rows no wider than the room, left to right like text', async () => {
    const nodes = Array.from({ length: 12 }, (_, i) => card(`s${i}`, { kindLabel: 'Agent' }))
    const edges = nodes.slice(1).map((node, i) => ({ from: `s${i}`, to: node.id }))
    const row = await layoutFlow(nodes, edges, false, false)
    const wrapped = await layoutFlow(nodes, edges, false, false, 1100)
    expect(row.wrapped).toBe(false)
    expect(wrapped.wrapped).toBe(true)
    expect(wrapped.width).toBeLessThanOrEqual(wrapWidth(1100))
    const rows = [...new Set(wrapped.nodes.map((n) => Math.round(n.y)))]
    expect(rows.length).toBeGreaterThan(2)
    const first = wrapped.nodes.filter((n) => Math.round(n.y) === rows[0])
    expect(first.map((n) => n.id)).toEqual(['s0', 's1', 's2'])
    const across = wrapped.edges.find((e) => e.from === 's2')!
    expect(across.points[0]!.y).toBeLessThan(across.points[across.points.length - 1]!.y)
    expect(foldRows(row, row.width + 10)).toBe(row)
  })
})

describe('wrapping what does not fold', () => {
  it('stacks the diagram when one group is still wider than the room', async () => {
    const steps = Array.from({ length: 10 }, (_, i) => card(`l${i}`, { parent: 'loop' }))
    const nodes = [card('start'), card('loop', { shape: 'group' }), ...steps, card('after')]
    const edges = [
      { from: 'start', to: 'loop' },
      ...steps.slice(1).map((node, i) => ({ from: `l${i}`, to: node.id })),
      { from: 'loop', to: 'after' },
    ]
    const layout = await layoutFlow(nodes, edges, false, false, 900)
    expect(layout.vertical).toBe(true)
    expect(layout.width).toBeLessThan(900)
  })

  it('gives each labelled connector between rows a label of its own, clear of the others', async () => {
    const nodes = [
      card('s0'),
      card('s1'),
      card('s2'),
      card('d', { shape: 'pill', glyph: 'decision' }),
      card('a'),
      card('b'),
      card('e', { shape: 'end', glyph: 'end' }),
    ]
    const edges = [
      { from: 's0', to: 's1' },
      { from: 's1', to: 's2' },
      { from: 's2', to: 'd' },
      { from: 'd', to: 'a', label: 'Account: open invoice count is more than 10' },
      { from: 'd', to: 'b', label: 'Account: open invoice count is less than 10' },
      { from: 'd', to: 'e', label: 'otherwise' },
    ]
    const layout = await layoutFlow(nodes, edges, false, false, 750)
    const labels = layout.edges.flatMap((edge) => {
      if (!edge.label || !edge.labelAt) return []
      const [w, h] = labelSize(edge.label)
      return [
        {
          x1: edge.labelAt.x - w / 2,
          x2: edge.labelAt.x + w / 2,
          y1: edge.labelAt.y - h / 2,
          y2: edge.labelAt.y + h / 2,
        },
      ]
    })
    expect(layout.wrapped).toBe(true)
    const at = new Map(layout.nodes.map((node) => [node.id, node]))
    const crossing = layout.edges.filter((edge) => {
      const from = at.get(edge.from)
      const to = at.get(edge.to)
      return edge.label && from && to && to.y >= from.y + from.height
    })
    expect(crossing.length).toBeGreaterThan(1)
    expect(labels).toHaveLength(3)
    for (const [i, p] of labels.entries())
      for (const q of labels.slice(i + 1))
        expect(p.x1 < q.x2 && q.x1 < p.x2 && p.y1 < q.y2 && q.y1 < p.y2).toBe(false)
  })
})

describe('connectors that skip a row', () => {
  it('run along the right margin, clear of the cards in the rows they pass', () => {
    const ids = ['a', 'b', 'c', 'd', 'e', 'f']
    const row = {
      nodes: ids.map((id, i) => ({
        id,
        x: 12 + i * 252,
        y: 12,
        width: 212,
        height: 92,
        group: false,
      })),
      edges: [
        {
          id: 'e0',
          from: 'a',
          to: 'f',
          points: [
            { x: 224, y: 58 },
            { x: 1272, y: 58 },
          ],
          labelAt: null,
        },
      ],
      width: 1496,
      height: 116,
      vertical: false,
      wrapped: false,
    }
    const folded = foldRows(row, 600)
    const at = new Map(folded.nodes.map((node) => [node.id, node]))
    const points = folded.edges[0]!.points
    const between = [at.get('c')!, at.get('d')!]
    expect(at.get('c')!.y).toBeGreaterThan(at.get('a')!.y)
    expect(at.get('f')!.y).toBeGreaterThan(at.get('c')!.y)
    for (const [i, b] of points.slice(1).entries()) {
      const a = points[i]!
      for (const node of between) {
        const x1 = Math.min(a.x, b.x)
        const x2 = Math.max(a.x, b.x)
        const y1 = Math.min(a.y, b.y)
        const y2 = Math.max(a.y, b.y)
        expect(
          x1 < node.x + node.width && x2 > node.x && y1 < node.y + node.height && y2 > node.y,
        ).toBe(false)
      }
    }
  })
})

describe('insertPoint', () => {
  const line = [
    { x: 0, y: 0 },
    { x: 200, y: 0 },
  ]

  it('sits in the middle of a connector, clear of its label', () => {
    expect(insertPoint(line)).toEqual({ x: 100, y: 0 })
    expect(insertPoint(line, { at: { x: 100, y: 0 }, text: 'yes' })).toEqual({ x: 160, y: 0 })
  })
})

describe('drop targets of a dragged card', () => {
  it('finds the allowed connector or slot nearest the pointer, within reach', () => {
    const layout: FlowLayout = {
      nodes: [
        { id: 'a', x: 0, y: 0, width: 100, height: 40, group: false },
        { id: 'b', x: 200, y: 0, width: 100, height: 40, group: false },
        { id: 'g', x: 0, y: 100, width: 300, height: 120, group: true },
        { id: 'slot', x: 20, y: 40, width: 32, height: 32, parent: 'g', group: false },
      ],
      edges: [
        {
          id: 'e0',
          from: 'a',
          to: 'b',
          points: [
            { x: 100, y: 20 },
            { x: 200, y: 20 },
          ],
          labelAt: null,
        },
        { id: 'e1', from: 'b', to: 'g', points: [], labelAt: null },
      ],
      width: 300,
      height: 220,
      vertical: false,
      wrapped: false,
    }
    const specs: FlowEdgeSpec[] = [
      { from: 'a', to: 'b', insert: { id: 'after-a', label: 'Add a step after A' } },
      { from: 'b', to: 'g', insert: { id: 'after-b', label: 'Add a step after B' } },
    ]
    const zones = dropZones(layout, specs, new Set(['after-a', 'slot']))
    expect(zones.map((zone) => [zone.id, zone.edges])).toEqual([
      ['slot', []],
      ['after-a', ['e0']],
    ])
    expect(zones[0]!.boxes[0]).toMatchObject({ x: 20, y: 140 })
    expect(nearestDrop(zones, { x: 150, y: 30 }, 28)).toBe('after-a')
    expect(nearestDrop(zones, { x: 30, y: 150 }, 28)).toBe('slot')
    expect(nearestDrop(zones, { x: 150, y: 80 }, 28)).toBeNull()
  })
})

describe('laneRows', () => {
  const base = (nodes: FlowNodeSpec[]): FlowLayout => ({
    nodes: nodes.map((node, index) => ({
      id: node.id,
      x: index * 260,
      y: 0,
      width: 212,
      height: 58,
      group: false,
    })),
    edges: [],
    width: nodes.length * 260,
    height: 58,
    vertical: false,
    wrapped: false,
  })

  it('keeps the left to right order, one row per lane, and never overlaps two cards of one lane', () => {
    const nodes = [
      card('a', { lane: 'x' }),
      card('b', { lane: 'y' }),
      card('c', { lane: 'x' }),
      card('d', { lane: 'x' }),
    ]
    const edges: FlowEdgeSpec[] = [
      { from: 'a', to: 'b' },
      { from: 'b', to: 'c' },
      { from: 'c', to: 'd' },
    ]
    const out = laneRows(base(nodes), nodes, edges, ['x', 'y'])
    const at = (id: string) => out.nodes.find((node) => node.id === id)!
    expect(at('a').y).toBe(at('c').y)
    expect(at('a').y).toBe(at('d').y)
    expect(at('b').y).toBeGreaterThan(at('a').y)
    expect(at('b').x).toBeGreaterThan(at('a').x)
    expect(at('c').x).toBeGreaterThan(at('b').x)
    expect(at('d').x).toBeGreaterThanOrEqual(at('c').x + at('c').width)
    expect(out.lanes?.map((lane) => lane.id)).toEqual(['x', 'y'])
    expect(out.height).toBe(2 * (out.lanes?.[0]?.height ?? 0))
    expect(out.edges.every((edge) => edge.points.length >= 2)).toBe(true)
  })

  it('draws a run as small cards in low rows, the start as a dot', () => {
    expect(nodeSize({ shape: 'card', tone: 'trigger' }, false, true)).toEqual([24, 24])
    expect(nodeSize({ shape: 'card', kindLabel: 'Agent', detail: 'x' }, false, true)).toEqual([
      84, 40,
    ])
    const nodes = [card('a', { lane: 'x' }), card('b', { lane: 'y' })]
    const small = base(nodes)
    small.nodes = small.nodes.map((node) => ({ ...node, width: 84, height: 40 }))
    const out = laneRows(small, nodes, [{ from: 'a', to: 'b' }], ['x', 'y'], true)
    expect(out.lanes?.[0]?.height).toBe(72)
    expect(out.labelWidth).toBe(160)
  })

  it('keeps every step clear of the lane label column on a narrow canvas', () => {
    const nodes = [card('a', { lane: 'x' }), card('b', { lane: 'x' }), card('c', { lane: 'y' })]
    const small = base(nodes)
    small.nodes = small.nodes.map((node) => ({ ...node, width: 84, height: 40 }))
    const flow = [
      { from: 'a', to: 'b' },
      { from: 'b', to: 'c' },
    ]
    const out = laneRows(small, nodes, flow, ['x', 'y'], true, true)
    expect(out.labelWidth).toBe(NARROW_LANE_LABEL)
    for (const node of out.nodes) expect(node.x).toBeGreaterThanOrEqual(NARROW_LANE_LABEL)
  })

  const fork = (lanes: [string, string]) => {
    const nodes = [
      card('p', { lane: 'x' }),
      card('a', { lane: lanes[0] }),
      card('b', { lane: lanes[1] }),
      card('j', { lane: 'x' }),
    ]
    const layout = base(nodes)
    layout.nodes = [
      { ...(layout.nodes[0] as FlowLayout['nodes'][number]), x: 0, y: 40 },
      { ...(layout.nodes[1] as FlowLayout['nodes'][number]), x: 260, y: 0 },
      { ...(layout.nodes[2] as FlowLayout['nodes'][number]), x: 260, y: 80 },
      { ...(layout.nodes[3] as FlowLayout['nodes'][number]), x: 520, y: 40 },
    ]
    const edges: FlowEdgeSpec[] = [
      { from: 'p', to: 'a' },
      { from: 'p', to: 'b' },
      { from: 'a', to: 'j' },
      { from: 'b', to: 'j' },
    ]
    const out = laneRows(
      { ...layout, edges: edges.map((e, i) => ({ id: `e${i}`, ...e, points: [], labelAt: null })) },
      nodes,
      edges,
      ['x', 'y'],
      true,
    )
    return { out, at: (id: string) => out.nodes.find((node) => node.id === id)! }
  }

  it('keeps parallel steps of one lane in one column, each on its own track', () => {
    const { out, at } = fork(['y', 'y'])
    expect(at('a').x).toBe(at('b').x)
    expect(at('b').y).toBeGreaterThanOrEqual(at('a').y + at('a').height)
    const [x, y] = out.lanes ?? []
    expect(y!.height).toBeGreaterThan(x!.height)
    expect(y!.y).toBe(x!.height)
    expect(at('a').y).toBeGreaterThanOrEqual(y!.y)
    expect(at('b').y + at('b').height).toBeLessThanOrEqual(y!.y + y!.height)
    expect(out.height).toBe(x!.height + y!.height)
    expect(at('j').x).toBeGreaterThan(at('a').x + at('a').width)
    expect(at('j').y).toBe(at('p').y)
    expect(out.edges.every((edge) => edge.points.length >= 2)).toBe(true)
  })

  it('keeps parallel steps of different lanes in one column, one track each', () => {
    const { out, at } = fork(['x', 'y'])
    expect(at('a').x).toBe(at('b').x)
    expect(at('a').y).toBe(at('p').y)
    expect(out.lanes?.map((lane) => lane.height)).toEqual([72, 72])
  })

  it('routes a connector back to an earlier step through the gap above its track', () => {
    const nodes = [card('p', { lane: 'x' }), card('a', { lane: 'x' })]
    const edges: FlowEdgeSpec[] = [
      { from: 'p', to: 'a' },
      { from: 'a', to: 'p', label: 'repeat', reference: true },
    ]
    const layout = base(nodes)
    const out = laneRows(
      { ...layout, edges: edges.map((e, i) => ({ id: `e${i}`, ...e, points: [], labelAt: null })) },
      nodes,
      edges,
      ['x'],
    )
    const back = out.edges[1]!
    const top = Math.min(...back.points.map((point) => point.y))
    expect(top).toBeLessThan(Math.min(...out.nodes.map((node) => node.y)))
    expect(top).toBeGreaterThanOrEqual(0)
    expect(back.points[back.points.length - 1]!.x).toBe(out.nodes[0]!.x)
    expect(out.width).toBeGreaterThanOrEqual(Math.max(...back.points.map((point) => point.x)))
  })

  it('lays out a flow with a connector back to its start in rows', async () => {
    const nodes = [card('p', { lane: 'x' }), card('a', { lane: 'y' }), card('b', { lane: 'x' })]
    const edges: FlowEdgeSpec[] = [
      { from: 'p', to: 'a' },
      { from: 'a', to: 'b' },
      { from: 'a', to: 'p', label: 'repeat', reference: true },
    ]
    const out = await layoutFlow(nodes, edges, false, false, undefined, ['x', 'y'], true)
    const at = (id: string) => out.nodes.find((node) => node.id === id)!
    expect(out.edges.map((edge) => edge.id)).toEqual(['e0', 'e1', 'e2'])
    expect(out.edges[2]?.label).toBe('repeat')
    expect(at('a').x).toBeGreaterThan(at('p').x)
    expect(at('b').x).toBeGreaterThan(at('a').x)
  })

  it('only draws rows for a flow without groups', () => {
    expect(supportsLaneRows([card('a')])).toBe(true)
    expect(supportsLaneRows([card('a', { shape: 'group' })])).toBe(false)
  })
})
