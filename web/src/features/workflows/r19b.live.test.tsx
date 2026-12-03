import { readFileSync } from 'node:fs'
import { describe, expect, it, vi } from 'vitest'
import { runStateOf } from '../../patterns/FlowDiagram'
import {
  LANE_CONTROLS_FRAME,
  MAP_HEIGHT,
  MAP_WIDTH,
  laneFit,
  layoutFlow,
  spreadLabels,
  type PlacedEdge,
  type PlacedNode,
  type Point,
} from '../../patterns/flowLayout'
import { diagramModel } from './diagram'
import { runLanes } from './runLanes'
import type { Definition } from './types'

vi.mock('../../patterns/FlowDiagram', async (importOriginal) => importOriginal())

const css = (path: string): string => readFileSync(new URL(path, import.meta.url), 'utf8')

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

describe('a rejected or refused step', () => {
  it('has its own state, apart from stopped', () => {
    expect(runStateOf({ tone: 'stopped', label: 'Refused', rejected: true })).toBe('rejected')
    expect(runStateOf({ tone: 'stopped', label: 'Rejected', rejected: true })).toBe('rejected')
    expect(runStateOf({ tone: 'stopped', label: 'Stopped' })).toBe('stopped')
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
