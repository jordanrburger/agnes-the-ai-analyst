import { describe, expect, it } from 'vitest'
import {
  absolutize,
  labelSize,
  layoutFlow,
  type FlowEdgeSpec,
  type FlowNodeSpec,
  type PlacedEdge,
  type Point,
} from './flowLayout'

const card = (id: string, title: string): FlowNodeSpec => ({
  id,
  shape: 'card',
  tone: 'action',
  glyph: 'action',
  title,
})

interface Box {
  left: number
  right: number
  top: number
  bottom: number
}

function labelBox(edge: PlacedEdge): Box {
  const at = edge.labelAt as Point
  const [width, height] = labelSize(edge.label ?? '')
  return {
    left: at.x - width / 2,
    right: at.x + width / 2,
    top: at.y - height / 2,
    bottom: at.y + height / 2,
  }
}

function crossed(box: Box, edge: PlacedEdge): boolean {
  for (let i = 1; i < edge.points.length; i++) {
    const a = edge.points[i - 1] as Point
    const b = edge.points[i] as Point
    const left = Math.min(a.x, b.x)
    const right = Math.max(a.x, b.x)
    const top = Math.min(a.y, b.y)
    const bottom = Math.max(a.y, b.y)
    if (left <= box.right && right >= box.left && top <= box.bottom && bottom >= box.top)
      return true
  }
  return false
}

const DECISION: FlowNodeSpec = { ...card('d', 'Passed on?'), shape: 'gate' }

const NODES: FlowNodeSpec[] = [
  card('s', 'Triage the request'),
  DECISION,
  card('a', 'Tell the customer'),
  card('b', 'Pass on to the parts finder'),
  card('e', 'Done'),
]

const EDGES: FlowEdgeSpec[] = [
  { from: 's', to: 'd' },
  { from: 'd', to: 'a', label: 'otherwise' },
  { from: 'd', to: 'b', label: 'Triage ok: pass on' },
  { from: 'a', to: 'e' },
  { from: 'b', to: 'e' },
]

describe('branch labels of a decision drawn top to bottom', () => {
  it('sit each on their own branch, clear of both branch lines', async () => {
    for (const compact of [false, true]) {
      const layout = await layoutFlow(NODES, EDGES, true, false, undefined, [], compact)
      expect(layout.vertical).toBe(true)
      const branches = layout.edges.filter((edge) => edge.from === 'd')
      expect(branches).toHaveLength(2)
      const boxes = absolutize(layout.nodes).filter((node) => !node.group)
      for (const edge of branches) {
        expect(edge.labelAt).not.toBeNull()
        const box = labelBox(edge)
        for (const line of branches) expect(crossed(box, line)).toBe(false)
        for (const node of boxes)
          expect(
            box.left < node.x + node.width &&
              node.x < box.right &&
              box.top < node.y + node.height &&
              node.y < box.bottom,
          ).toBe(false)
        const own = edge.points.slice(1).some((point, i) => {
          const a = edge.points[i] as Point
          if (a.x !== point.x) return false
          const top = Math.min(a.y, point.y)
          const bottom = Math.max(a.y, point.y)
          const middle = (box.top + box.bottom) / 2
          const near = Math.min(Math.abs(box.left - a.x), Math.abs(box.right - a.x))
          return middle >= top && middle <= bottom && near <= 12
        })
        expect(own).toBe(true)
      }
    }
  })
})
