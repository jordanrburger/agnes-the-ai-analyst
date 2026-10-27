import type { ELK as ElkApi, ElkNode, LayoutOptions } from 'elkjs/lib/elk-api'
import type { StatusTone } from './statusWords'

export type FlowTone = 'trigger' | 'agent' | 'action' | 'person' | 'flow'

export type FlowShape = 'card' | 'gate' | 'stack' | 'pill' | 'end' | 'group'

export type FlowGlyph =
  | 'agent'
  | 'action'
  | 'person'
  | 'approval'
  | 'schedule'
  | 'start'
  | 'decision'
  | 'fork'
  | 'repeat'
  | 'workflow'
  | 'check'
  | 'end'

export interface FlowNodeSpec {
  id: string
  shape: FlowShape
  tone: FlowTone
  glyph: FlowGlyph
  title: string
  kindLabel?: string
  detail?: string
  logo?: string
  parent?: string
  openable?: boolean
  branches?: boolean
}

export interface FlowEdgeSpec {
  from: string
  to: string
  label?: string
  title?: string
}

export interface FlowStatus {
  tone: StatusTone
  label: string
  finished?: boolean
  skipped?: boolean
}

export interface Point {
  x: number
  y: number
}

export interface PlacedNode {
  id: string
  x: number
  y: number
  width: number
  height: number
  parent?: string
  group: boolean
}

export interface PlacedEdge {
  id: string
  from: string
  to: string
  label?: string
  title?: string
  points: Point[]
  labelAt: Point | null
}

export interface FlowLayout {
  nodes: PlacedNode[]
  edges: PlacedEdge[]
  width: number
  height: number
  vertical: boolean
}

export const NARROW_PX = 640
export const SHRINK_TO_STACK = 0.72
export const GROW_BACK_TO_ROW = 0.9
export const MAX_FLOW_NODES = 402

const GROUP_PADDING = '[top=38,left=16,bottom=16,right=16]'
const EMPTY_GROUP = { width: 200, height: 84 }

export function nodeSize(spec: Pick<FlowNodeSpec, 'shape'>, narrow: boolean): [number, number] {
  switch (spec.shape) {
    case 'pill':
      return [narrow ? 150 : 176, 38]
    case 'end':
      return [96, 38]
    default:
      return [narrow ? 200 : 212, 74]
  }
}

export function shortLabel(text: string, narrow: boolean): string {
  const max = narrow ? 26 : 64
  return text.length > max ? `${text.slice(0, max - 1).trimEnd()}…` : text
}

export function labelSize(text: string): [number, number] {
  return [text.length * 6.6 + 18, 20]
}

export function nextVertical(
  current: boolean,
  availableWidth: number,
  rowWidth: number | null,
): boolean {
  if (availableWidth < NARROW_PX) return true
  if (rowWidth === null || rowWidth <= 0) return false
  const ratio = availableWidth / rowWidth
  return current ? ratio < GROW_BACK_TO_ROW : ratio < SHRINK_TO_STACK
}

export function elkOptions(vertical: boolean, narrow: boolean): LayoutOptions {
  return {
    'elk.algorithm': 'layered',
    'elk.direction': vertical ? 'DOWN' : 'RIGHT',
    'elk.edgeRouting': 'ORTHOGONAL',
    'elk.layered.spacing.nodeNodeBetweenLayers': vertical ? '44' : '48',
    'elk.spacing.nodeNode': narrow ? '22' : '26',
    'elk.spacing.edgeLabel': '4',
    'elk.layered.spacing.edgeNodeBetweenLayers': '18',
    'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF',
    'elk.layered.nodePlacement.bk.fixedAlignment': 'BALANCED',
    'elk.hierarchyHandling': 'INCLUDE_CHILDREN',
    'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
    'elk.edgeLabels.placement': 'CENTER',
  }
}

function labelOf(text: string) {
  const [width, height] = labelSize(text)
  return { text, width, height }
}

export function buildElkGraph(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  vertical: boolean,
  narrow: boolean,
): ElkNode {
  const byParent = new Map<string, FlowNodeSpec[]>()
  for (const node of nodes) {
    const key = node.parent ?? ''
    byParent.set(key, [...(byParent.get(key) ?? []), node])
  }
  const build = (node: FlowNodeSpec): ElkNode => {
    const kids = byParent.get(node.id)
    if (node.shape === 'group' && kids) {
      return {
        id: node.id,
        layoutOptions: {
          'elk.padding': GROUP_PADDING,
          'elk.direction': vertical ? 'DOWN' : 'RIGHT',
        },
        children: kids.map(build),
      }
    }
    if (node.shape === 'group') return { id: node.id, ...EMPTY_GROUP }
    const [width, height] = nodeSize(node, narrow)
    return { id: node.id, width, height }
  }
  return {
    id: 'root',
    layoutOptions: elkOptions(vertical, narrow),
    children: (byParent.get('') ?? []).map(build),
    edges: [
      ...edges.map((edge, index) => ({
        id: `e${index}`,
        sources: [edge.from],
        targets: [edge.to],
        labels: edge.label ? [labelOf(shortLabel(edge.label, narrow))] : [],
      })),
      ...(narrow ? stackingEdges(nodes, edges) : []),
    ],
  }
}

function stackingEdges(nodes: readonly FlowNodeSpec[], edges: readonly FlowEdgeSpec[]) {
  const targets = new Set(edges.map((edge) => edge.to))
  const out: { id: string; sources: string[]; targets: string[] }[] = []
  for (const group of nodes.filter((node) => node.branches)) {
    const heads = nodes.filter((node) => node.parent === group.id && !targets.has(node.id))
    for (let i = 1; i < heads.length; i++) {
      out.push({
        id: `stack${group.id}:${i}`,
        sources: [(heads[i - 1] as FlowNodeSpec).id],
        targets: [(heads[i] as FlowNodeSpec).id],
      })
    }
  }
  return out
}

export function readElkResult(
  result: ElkNode,
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  vertical: boolean,
  narrow: boolean,
): FlowLayout {
  const placed: PlacedNode[] = []
  const walk = (list: readonly ElkNode[], parent: string | undefined) => {
    for (const item of list) {
      const spec = nodes.find((node) => node.id === item.id)
      placed.push({
        id: item.id,
        x: item.x ?? 0,
        y: item.y ?? 0,
        width: item.width ?? 0,
        height: item.height ?? 0,
        parent,
        group: spec?.shape === 'group',
      })
      if (item.children) walk(item.children, item.id)
    }
  }
  walk(result.children ?? [], undefined)
  const rootLevel = new Set(placed.filter((node) => node.parent === undefined).map((n) => n.id))
  const routed = (result.edges ?? []).slice(0, edges.length).map((edge, index) => {
    const spec = edges[index]
    const section = edge.sections?.[0]
    const label = edge.labels?.[0]
    const sameLevel = spec !== undefined && rootLevel.has(spec.from) && rootLevel.has(spec.to)
    const points =
      section && sameLevel
        ? orthogonal(
            [section.startPoint, ...(section.bendPoints ?? []), section.endPoint],
            vertical,
          )
        : []
    return {
      id: `e${index}`,
      from: spec?.from ?? '',
      to: spec?.to ?? '',
      label: spec?.label ? shortLabel(spec.label, narrow) : undefined,
      title: spec?.title || spec?.label,
      points,
      labelAt: label && points.length >= 2 ? labelOnPath(points) : null,
    }
  })
  return {
    nodes: placed,
    edges: routed,
    width: result.width ?? 0,
    height: result.height ?? 0,
    vertical,
  }
}

let elk: Promise<ElkApi> | undefined

function engine(): Promise<ElkApi> {
  elk ??= import('elkjs/lib/elk.bundled.js')
    .then(({ default: Elk }) => new Elk())
    .catch((error) => {
      elk = undefined
      throw error
    })
  return elk
}

export async function layoutFlow(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  vertical: boolean,
  narrow: boolean,
): Promise<FlowLayout> {
  const result = await (await engine()).layout(buildElkGraph(nodes, edges, vertical, narrow))
  return readElkResult(result, nodes, edges, vertical, narrow)
}

export function orthogonal(points: readonly Point[], vertical: boolean): Point[] {
  const out: Point[] = []
  for (const point of points) {
    const last = out[out.length - 1]
    if (last && last.x !== point.x && last.y !== point.y) {
      if (vertical) {
        const mid = (last.y + point.y) / 2
        out.push({ x: last.x, y: mid }, { x: point.x, y: mid })
      } else {
        const mid = (last.x + point.x) / 2
        out.push({ x: mid, y: last.y }, { x: mid, y: point.y })
      }
    }
    out.push(point)
  }
  return out
}

interface Segment {
  a: Point
  b: Point
  length: number
}

const longest = (segments: readonly Segment[]): Segment | undefined =>
  segments.reduce<Segment | undefined>(
    (top, s) => (!top || s.length > top.length ? s : top),
    undefined,
  )

export function labelOnPath(points: readonly Point[]): Point {
  const segments: Segment[] = []
  for (let i = 1; i < points.length; i++) {
    const a = points[i - 1] as Point
    const b = points[i] as Point
    segments.push({ a, b, length: Math.abs(b.x - a.x) + Math.abs(b.y - a.y) })
  }
  const chosen =
    longest(segments.filter((s) => s.a.y === s.b.y && s.length >= 40)) ?? longest(segments)
  if (!chosen) return points[0] as Point
  if (chosen.a.x === chosen.b.x && chosen.length > 56) {
    return { x: chosen.a.x, y: chosen.a.y + Math.sign(chosen.b.y - chosen.a.y) * 28 }
  }
  return { x: (chosen.a.x + chosen.b.x) / 2, y: (chosen.a.y + chosen.b.y) / 2 }
}

export const MIN_NARROW_ZOOM = 0.85

export function narrowZoom(availableWidth: number, layoutWidth: number): number {
  const fit = (availableWidth - 24) / Math.max(layoutWidth, 1)
  return Math.max(MIN_NARROW_ZOOM, Math.min(1, fit))
}

export function overflowsNarrow(availableWidth: number, layoutWidth: number): boolean {
  return layoutWidth * narrowZoom(availableWidth, layoutWidth) > availableWidth - 12
}

export function narrowViewport(
  layout: FlowLayout,
  availableWidth: number,
  focusId: string | undefined,
): { x: number; y: number; zoom: number } {
  const zoom = narrowZoom(availableWidth, layout.width)
  const roots = layout.nodes.filter((n) => !n.parent)
  const focus = roots.find((n) => n.id === focusId) ?? roots[0]
  if (!overflowsNarrow(availableWidth, layout.width) || !focus) {
    return { x: Math.max(12, (availableWidth - layout.width * zoom) / 2), y: 24, zoom }
  }
  const centred = availableWidth / 2 - (focus.x + focus.width / 2) * zoom
  const lowest = 12 - focus.x * zoom
  const highest = availableWidth - 12 - (focus.x + focus.width) * zoom
  return { x: Math.min(highest, Math.max(lowest, centred)), y: 24, zoom }
}

export function marksStatus(status: FlowStatus): boolean {
  return !status.finished && !status.skipped
}

export function roundedPath(points: readonly Point[], radius = 10): string {
  const first = points[0]
  if (!first) return ''
  let path = `M${first.x},${first.y}`
  for (let i = 1; i < points.length - 1; i++) {
    const a = points[i - 1] as Point
    const b = points[i] as Point
    const c = points[i + 1] as Point
    const before = Math.min(radius, Math.hypot(b.x - a.x, b.y - a.y) / 2)
    const after = Math.min(radius, Math.hypot(c.x - b.x, c.y - b.y) / 2)
    const ux = Math.sign(b.x - a.x)
    const uy = Math.sign(b.y - a.y)
    const vx = Math.sign(c.x - b.x)
    const vy = Math.sign(c.y - b.y)
    path += ` L${b.x - ux * before},${b.y - uy * before} Q${b.x},${b.y} ${b.x + vx * after},${b.y + vy * after}`
  }
  const last = points[points.length - 1] as Point
  return `${path} L${last.x},${last.y}`
}
