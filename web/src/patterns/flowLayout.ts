import type { ELK as ElkApi, ElkNode, LayoutOptions } from 'elkjs/lib/elk-api'
import type { IdentityName } from './identityColors'
import type { StatusTone } from './statusWords'

export type FlowTone = 'trigger' | 'agent' | 'action' | 'person' | 'flow'

export type FlowShape = 'card' | 'gate' | 'stack' | 'pill' | 'end' | 'group' | 'slot'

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
  | 'space'
  | 'artifact'
  | 'page'
  | 'locked'
  | 'add'
  | 'app'
  | 'database'
  | 'plug'
  | 'globe'
  | 'mail'
  | 'phone'
  | 'message'
  | 'ticket'
  | 'tasks'

export interface FlowNodeSpec {
  id: string
  shape: FlowShape
  tone: FlowTone
  glyph: FlowGlyph
  title: string
  kindLabel?: string
  detail?: string
  note?: string
  noteTarget?: string
  logo?: string
  parent?: string
  href?: string
  openable?: boolean
  branches?: boolean
  scope?: 'branch' | 'decision'
  unit?: string
  lane?: string
}

export interface FlowLane {
  id: string
  label: string
  color?: IdentityName
  glyph?: FlowGlyph
  subtitle?: string
  avatar?: string
}

export interface FlowInsert {
  id: string
  label: string
}

export interface FlowEdgeSpec {
  reference?: boolean
  from: string
  to: string
  label?: string
  title?: string
  insert?: FlowInsert
}

export interface FlowStatus {
  tone: StatusTone
  label: string
  finished?: boolean
  skipped?: boolean
  rejected?: boolean
}

export interface FlowProblem {
  count: number
  label: string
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
  unit?: string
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

export interface PlacedLane {
  id: string
  y: number
  height: number
}

export interface FlowLayout {
  nodes: PlacedNode[]
  edges: PlacedEdge[]
  width: number
  height: number
  vertical: boolean
  wrapped: boolean
  lanes?: PlacedLane[]
  labelWidth?: number
}

export const NARROW_PX = 640
export const SHRINK_TO_STACK = 0.72
export const GROW_BACK_TO_ROW = 0.9
export const MAX_FLOW_NODES = 402
export const SLOT_SIZE = 32
export const WRAP_STEP = 64
export const FIT_PADDING = 0.1
export const MAX_FRAME = 1600
const INSERT_CLEAR = 14
const FOLD_MARGIN = 12
const ROW_GAP = 48
const JOG = 14
const TRACK = 8
const LABEL_TRACK = 26
const FOLD_SLACK = 1.2
const FOLD_EDGE = FOLD_MARGIN + JOG + TRACK
export const LANE_LABEL_WIDTH = 176
const LANE_PAD = 14
const LANE_GAP = 44
const LANE_TURN = 12
export const COMPACT_CARD: readonly [number, number] = [84, 40]
export const COMPACT_CARD_MAX = 160
const CHIP_CHROME = 34
const CHIP_CHAR = 6.3
const CHIP_WRAP = 1.2
const CHIP_STEP = 4
export const COMPACT_DOT = 24
const COMPACT_GROUP_MIN = 200
const COMPACT_LANE = { label: 160, pad: 7, gap: 14 } as const
export const NARROW_LANE_LABEL = 48

const GROUP_PADDING = '[top=46,left=16,bottom=14,right=16]'
const COMPACT_GROUP_FIT = 136
const COMPACT_GROUP_MAX = 280
const GROUP_TITLE_CHAR = 6.6
const GROUP_TITLE_CHROME = 76

function groupFit(title: string | undefined): number {
  const wanted = Math.ceil((title ?? '').length * GROUP_TITLE_CHAR + GROUP_TITLE_CHROME)
  return Math.min(COMPACT_GROUP_MAX, Math.max(COMPACT_GROUP_FIT, wanted))
}
const EMPTY_GROUP = { width: 200, height: 84 }

export const CARD_TYPE = {
  padY: 10,
  border: 1,
  gap: 1,
  kindLine: 16,
  titleLine: 18,
  titleLines: 2,
  detailLine: 16,
} as const

export function cardTypeVars(): Record<string, string> {
  return {
    '--flow-card-pad-y': `${CARD_TYPE.padY}px`,
    '--flow-card-gap': `${CARD_TYPE.gap}px`,
    '--flow-kind-line': `${CARD_TYPE.kindLine}px`,
    '--flow-title-line': `${CARD_TYPE.titleLine}px`,
    '--flow-detail-line': `${CARD_TYPE.detailLine}px`,
  }
}

export function cardHeight(spec: Pick<FlowNodeSpec, 'kindLabel' | 'detail' | 'note'>): number {
  const t = CARD_TYPE
  const frame = 2 * (t.padY + t.border)
  const kind = spec.kindLabel ? t.kindLine + t.gap : 0
  const detail = spec.detail ? t.detailLine + t.gap : 0
  const note = spec.note ? t.detailLine + t.gap : 0
  return frame + t.titleLine * t.titleLines + kind + detail + note
}

export function chipWidth(title: string | undefined): number {
  const line = ((title ?? '').trim().length * CHIP_CHAR * CHIP_WRAP) / 2
  const longest = Math.max(
    0,
    ...(title ?? '')
      .trim()
      .split(/\s+/)
      .map((word) => word.length),
  )
  const word = longest * CHIP_CHAR + CHIP_CHROME + CHIP_STEP
  const wanted = Math.ceil(Math.max(line + CHIP_CHROME, word) / CHIP_STEP) * CHIP_STEP
  return Math.min(COMPACT_CARD_MAX, Math.max(COMPACT_CARD[0], wanted))
}

export function nodeSize(
  spec: Pick<FlowNodeSpec, 'shape' | 'kindLabel' | 'detail' | 'note'> & {
    tone?: FlowTone
    title?: string
    id?: string
    unit?: string
  },
  narrow: boolean,
  compact = false,
): [number, number] {
  if (compact && spec.shape !== 'slot' && spec.shape !== 'group')
    return isDot(spec) ? [COMPACT_DOT, COMPACT_DOT] : [chipWidth(spec.title), COMPACT_CARD[1]]
  switch (spec.shape) {
    case 'pill':
      return [narrow ? 150 : 176, 38]
    case 'end':
      return [96, 38]
    case 'slot':
      return [SLOT_SIZE, SLOT_SIZE]
    default:
      return [narrow ? 200 : 212, cardHeight(spec)]
  }
}

export function isDot(
  spec: Pick<FlowNodeSpec, 'shape'> & {
    tone?: FlowTone
    id?: string
    unit?: string
  },
): boolean {
  return (
    spec.shape === 'end' ||
    spec.tone === 'trigger' ||
    (spec.shape === 'pill' && spec.unit !== undefined && spec.unit !== spec.id)
  )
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
  wrap = false,
): boolean {
  if (availableWidth < NARROW_PX) return true
  if (wrap || rowWidth === null || rowWidth <= 0) return false
  const ratio = availableWidth / rowWidth
  return current ? ratio < GROW_BACK_TO_ROW : ratio < SHRINK_TO_STACK
}

export function wrapWidth(availableWidth: number): number {
  const room = (availableWidth - 24) / (1 + FIT_PADDING)
  return Math.max(WRAP_STEP, Math.floor(room / WRAP_STEP) * WRAP_STEP)
}

export function elkOptions(vertical: boolean, narrow: boolean, compact = false): LayoutOptions {
  return {
    'elk.algorithm': 'layered',
    'elk.direction': vertical ? 'DOWN' : 'RIGHT',
    'elk.edgeRouting': 'ORTHOGONAL',
    'elk.layered.spacing.nodeNodeBetweenLayers': compact ? '16' : vertical ? '34' : '40',
    'elk.spacing.nodeNode': compact ? '14' : narrow ? '22' : '26',
    'elk.spacing.edgeLabel': '8',
    'elk.spacing.edgeNode': '12',
    'elk.layered.spacing.edgeNodeBetweenLayers': '16',
    'elk.layered.nodePlacement.strategy': 'BRANDES_KOEPF',
    'elk.layered.nodePlacement.bk.fixedAlignment': 'BALANCED',
    'elk.hierarchyHandling': 'INCLUDE_CHILDREN',
    'elk.layered.considerModelOrder.strategy': 'NODES_AND_EDGES',
    'elk.layered.cycleBreaking.strategy': 'MODEL_ORDER',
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
  compact = false,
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
          'elk.nodeSize.constraints': 'MINIMUM_SIZE',
          'elk.nodeSize.minimum': `(${compact ? groupFit(node.title) : COMPACT_GROUP_MIN}, 0)`,
        },
        children: kids.map(build),
      }
    }
    if (node.shape === 'group') return { id: node.id, ...EMPTY_GROUP }
    const [width, height] = nodeSize(node, narrow, compact)
    return { id: node.id, width, height }
  }
  return {
    id: 'root',
    layoutOptions: elkOptions(vertical, narrow, compact),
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
  wrapped = false,
): FlowLayout {
  const placed: PlacedNode[] = []
  const linked = new Set(
    edges.flatMap((edge) => [`${edge.from}>${edge.to}`, `${edge.to}>${edge.from}`]),
  )
  const columnOf = (item: ElkNode): ElkNode[] => {
    const kids = item.children ?? []
    const parallel =
      !vertical &&
      kids.length > 1 &&
      kids.every(
        (kid) =>
          !kid.children &&
          kids.every((other) => other === kid || !linked.has(`${kid.id}>${other.id}`)),
      )
    if (!parallel) return kids
    const widest = Math.max(...kids.map((kid) => kid.width ?? 0))
    const left = Math.max(0, ((item.width ?? 0) - widest) / 2)
    return kids.map((kid) => ({ ...kid, x: left }))
  }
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
        unit: spec?.unit,
      })
      if (item.children) walk(columnOf(item), item.id)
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
    edges: spreadLabels(routed, placed, vertical),
    width: result.width ?? 0,
    height: result.height ?? 0,
    vertical,
    wrapped,
  }
}

interface LabelBox {
  left: number
  top: number
  right: number
  bottom: number
}

const LABEL_GAP = 4
const BESIDE_GAP = 2
const LANE_CLEAR = 4
const BADGE_ROOM = 10
const HEADER_BAND = 30
const LABEL_STOPS = [0.5, 0.3, 0.7, 0.15, 0.85, 0.4, 0.6, 0.22, 0.78] as const

function labelBox(at: Point, text: string): LabelBox {
  const [width, height] = labelSize(text)
  return {
    left: at.x - width / 2 - LABEL_GAP,
    right: at.x + width / 2 + LABEL_GAP,
    top: at.y - height / 2 - LABEL_GAP,
    bottom: at.y + height / 2 + LABEL_GAP,
  }
}

const clashes = (a: LabelBox, b: LabelBox): boolean =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom

function besideSpots(edge: PlacedEdge, edges: readonly PlacedEdge[], width: number): Point[] {
  const upright = (points: readonly Point[]) =>
    points.slice(1).flatMap((point, i) => {
      const a = points[i] as Point
      return a.x === point.x && a.y !== point.y ? [{ a, b: point }] : []
    })
  const others = edges
    .filter((other) => other.id !== edge.id && other.from === edge.from)
    .flatMap((other) => upright(other.points).map((segment) => segment.a.x))
  return upright(edge.points)
    .sort((one, two) => Math.abs(two.b.y - two.a.y) - Math.abs(one.b.y - one.a.y))
    .flatMap(({ a, b }) => {
      const side = others.some((x) => x > a.x) ? -1 : 1
      const x = a.x + side * (width / 2 + LABEL_GAP + BESIDE_GAP)
      return LABEL_STOPS.map((stop) => ({ x, y: a.y + (b.y - a.y) * stop }))
    })
}

export function spreadLabels(
  edges: readonly PlacedEdge[],
  nodes: readonly PlacedNode[],
  vertical = false,
): PlacedEdge[] {
  const cards: LabelBox[] = absolutize(nodes)
    .filter((node) => !node.group)
    .map((node) => ({
      left: node.x,
      right: node.x + node.width,
      top: node.y,
      bottom: node.y + node.height,
    }))
  const headers: LabelBox[] = absolutize(nodes)
    .filter((node) => node.group)
    .map((node) => ({
      left: node.x,
      right: node.x + node.width,
      top: node.y,
      bottom: node.y + HEADER_BAND,
    }))
  const taken: LabelBox[] = []
  const free = (box: LabelBox) => !taken.some((other) => clashes(box, other))
  const lines = edges.flatMap((edge) =>
    edge.points.slice(1).map((point, i) => {
      const a = edge.points[i] as Point
      return {
        id: edge.id,
        box: {
          left: Math.min(a.x, point.x),
          right: Math.max(a.x, point.x),
          top: Math.min(a.y, point.y),
          bottom: Math.max(a.y, point.y),
        },
      }
    }),
  )
  return edges.map((edge) => {
    if (!edge.label || !edge.labelAt || edge.points.length < 2) return edge
    const text = edge.label
    const clearOfLines = (box: LabelBox) =>
      !lines.some((line) => line.id !== edge.id && clashes(box, line.box))
    const fits = (at: Point) => {
      const box = labelBox(at, text)
      return free(box) && clearOfLines(box) && !headers.some((header) => clashes(box, header))
    }
    const beside = vertical
      ? besideSpots(edge, edges, labelSize(text)[0]).find(
          (spot) => fits(spot) && !cards.some((card) => clashes(labelBox(spot, text), card)),
        )
      : undefined
    let at = beside ?? edge.labelAt
    if (!beside && !fits(at)) {
      const segments: Segment[] = []
      for (let i = 1; i < edge.points.length; i++) {
        const a = edge.points[i - 1] as Point
        const b = edge.points[i] as Point
        segments.push({ a, b, length: Math.abs(b.x - a.x) + Math.abs(b.y - a.y) })
      }
      const spots = [...segments]
        .sort((one, two) => two.length - one.length)
        .flatMap((segment) =>
          LABEL_STOPS.map((stop) => ({
            x: segment.a.x + (segment.b.x - segment.a.x) * stop,
            y: segment.a.y + (segment.b.y - segment.a.y) * stop,
          })),
        )
      at = spots.find(fits) ?? spots.find((spot) => free(labelBox(spot, text))) ?? edge.labelAt
    }
    taken.push(labelBox(at, text))
    return at === edge.labelAt ? edge : { ...edge, labelAt: at }
  })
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

export function drawableEdges(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
): { kept: FlowEdgeSpec[]; keptAt: number[]; dropped: FlowEdgeSpec[] } {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const reachable = (node: FlowNodeSpec): boolean => {
    const seen = new Set<string>()
    for (let at = node.parent; at !== undefined; at = byId.get(at)?.parent) {
      if (seen.has(at) || byId.get(at)?.shape !== 'group') return false
      seen.add(at)
    }
    return true
  }
  const drawn = new Set(nodes.filter(reachable).map((node) => node.id))
  const kept: FlowEdgeSpec[] = []
  const keptAt: number[] = []
  const dropped: FlowEdgeSpec[] = []
  edges.forEach((edge, index) => {
    if (drawn.has(edge.from) && drawn.has(edge.to)) {
      kept.push(edge)
      keptAt.push(index)
    } else dropped.push(edge)
  })
  return { kept, keptAt, dropped }
}

export async function layoutFlow(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  vertical: boolean,
  narrow: boolean,
  available?: number,
  rows?: readonly string[],
  compact = false,
): Promise<FlowLayout> {
  const { kept, keptAt, dropped } = drawableEdges(nodes, edges)
  if (dropped.length === 0)
    return layoutDrawable(nodes, edges, vertical, narrow, available, rows, compact)
  console.warn(
    'Flow diagram: dropped edges that point at nodes it does not draw',
    dropped.map((edge) => `${edge.from} > ${edge.to}`),
  )
  const layout = await layoutDrawable(nodes, kept, vertical, narrow, available, rows, compact)
  const byOriginal = new Map(keptAt.map((original, at) => [original, layout.edges[at]]))
  return {
    ...layout,
    edges: edges.map((edge, index) => {
      const placed = byOriginal.get(index)
      return placed
        ? { ...placed, id: `e${index}` }
        : {
            id: `e${index}`,
            from: edge.from,
            to: edge.to,
            label: undefined,
            title: edge.title || edge.label,
            points: [],
            labelAt: null,
          }
    }),
  }
}

async function layoutDrawable(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  vertical: boolean,
  narrow: boolean,
  available?: number,
  rows?: readonly string[],
  compact = false,
): Promise<FlowLayout> {
  const elk = await engine()
  if (rows && rows.length > 0 && supportsLaneRows(nodes)) {
    const flow = edges.filter((edge) => !edge.reference)
    const flat = await elk.layout(buildElkGraph(nodes, flow, false, narrow, compact))
    const placed = readElkResult(flat, nodes, flow, false, narrow)
    return laneRows(
      { ...placed, edges: unrouted(edges, narrow) },
      nodes,
      edges,
      rows,
      compact,
      narrow,
    )
  }
  const result = await elk.layout(buildElkGraph(nodes, edges, vertical, narrow, compact))
  const row = readElkResult(result, nodes, edges, vertical, narrow)
  if (vertical || available === undefined) return row
  const target = wrapWidth(available)
  const folded = respread(foldRows(row, target))
  if (folded.width <= target * FOLD_SLACK) return folded
  const tall = await elk.layout(buildElkGraph(nodes, edges, true, narrow, compact))
  const stacked = readElkResult(tall, nodes, edges, true, narrow)
  return viewScale(stacked, available) > viewScale(folded, available) ? stacked : folded
}

function respread(layout: FlowLayout): FlowLayout {
  return { ...layout, edges: spreadLabels(layout.edges, layout.nodes) }
}

export function supportsLaneRows(nodes: readonly FlowNodeSpec[]): boolean {
  return nodes.every((node) => node.shape !== 'group' && node.parent === undefined)
}

function unrouted(edges: readonly FlowEdgeSpec[], narrow: boolean): PlacedEdge[] {
  return edges.map((edge, index) => ({
    id: `e${index}`,
    from: edge.from,
    to: edge.to,
    label: edge.label ? shortLabel(edge.label, narrow) : undefined,
    title: edge.title || edge.label,
    points: [],
    labelAt: null,
  }))
}

interface Seat {
  lane: number
  track: number
}

function freeTrack(rights: readonly number[], reach: number, preferred: readonly number[]): number {
  const fits = (track: number) => (rights[track] ?? -Infinity) <= reach
  const own = preferred.find(fits)
  if (own !== undefined) return own
  const first = rights.findIndex((_, index) => fits(index))
  return first < 0 ? rights.length : first
}

export function laneRows(
  row: FlowLayout,
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  order: readonly string[],
  compact = false,
  narrow = false,
): FlowLayout {
  if (order.length === 0) return row
  const labelWidth = narrow ? NARROW_LANE_LABEL : compact ? COMPACT_LANE.label : LANE_LABEL_WIDTH
  const pad = compact ? COMPACT_LANE.pad : LANE_PAD
  const gap = compact ? COMPACT_LANE.gap : LANE_GAP
  const laneOf = new Map(nodes.map((node) => [node.id, node.lane]))
  const rowOf = (id: string) => Math.max(0, order.indexOf(laneOf.get(id) ?? ''))
  const index = new Map(nodes.map((node, at) => [node.id, at]))
  const layers: PlacedNode[][] = []
  let reach = -Infinity
  for (const node of [...row.nodes].filter((n) => !n.group).sort((a, b) => a.x - b.x)) {
    if (node.x < reach) {
      ;(layers[layers.length - 1] as PlacedNode[]).push(node)
      reach = Math.max(reach, node.x + node.width)
    } else {
      layers.push([node])
      reach = node.x + node.width
    }
  }
  const layerOf = new Map<string, PlacedNode[]>()
  const layerLeft = new Map<string, number>()
  for (const layer of layers) {
    const start = Math.min(...layer.map((n) => n.x))
    for (const node of layer) {
      layerOf.set(node.id, layer)
      layerLeft.set(node.id, start)
    }
  }
  const left = (node: PlacedNode): number => layerLeft.get(node.id) ?? node.x
  const cell = Math.max(0, ...row.nodes.map((node) => node.height))
  const before = new Map<string, string[]>()
  for (const edge of edges) {
    if (!edge.reference) before.set(edge.to, [...(before.get(edge.to) ?? []), edge.from])
  }
  const widths = new Map(row.nodes.map((node) => [node.id, node.width]))
  const xs = new Map<string, number>()
  const seats = new Map<string, Seat>()
  const tracks: number[][] = order.map(() => [])
  const reading = (a: PlacedNode, b: PlacedNode) =>
    (index.get(a.id) ?? 0) - (index.get(b.id) ?? 0) || a.y - b.y
  const queue = [...row.nodes].sort(
    (a, b) => left(a) - left(b) || (a.group ? -1 : 0) - (b.group ? -1 : 0) || reading(a, b),
  )
  const start = (node: PlacedNode): number => {
    let x = left(node) + labelWidth
    for (const from of before.get(node.id) ?? []) {
      const at = xs.get(from)
      if (at !== undefined) x = Math.max(x, at + (widths.get(from) ?? 0) + gap)
    }
    return x
  }
  const common = new Map<PlacedNode[], number>()
  for (const node of queue) {
    const lane = rowOf(node.id)
    const layer = layerOf.get(node.id)
    let x = start(node)
    if (layer) {
      let shared = common.get(layer)
      if (shared === undefined) {
        shared = Math.max(...layer.map(start))
        common.set(layer, shared)
      }
      x = shared
    }
    const sources = before.get(node.id) ?? []
    const rights = tracks[lane] as number[]
    const track = freeTrack(
      rights,
      x - gap,
      sources.flatMap((from) => {
        const seat = seats.get(from)
        return seat && seat.lane === lane ? [seat.track] : []
      }),
    )
    rights[track] = x + node.width
    xs.set(node.id, x)
    seats.set(node.id, { lane, track })
  }
  const natural = tracks.map((rights) => {
    const count = Math.max(1, rights.length)
    return count * cell + (count + 1) * pad
  })
  const heights = natural.map((h) => Math.max(h, LANE_MIN_HEIGHT))
  const slack = heights.map((h, index) => (h - (natural[index] as number)) / 2)
  const tops = heights.map((_, index) => heights.slice(0, index).reduce((sum, h) => sum + h, 0))
  const trackTop = (seat: Seat) =>
    (tops[seat.lane] as number) + (slack[seat.lane] as number) + pad + seat.track * (cell + pad)
  const placed = new Map<string, PlacedNode>()
  for (const node of row.nodes) {
    const seat = seats.get(node.id)
    const x = xs.get(node.id)
    if (!seat || x === undefined) continue
    placed.set(node.id, { ...node, x, y: trackTop(seat) + (cell - node.height) / 2 })
  }
  const sameRow = (a: string, b: string) => {
    const one = seats.get(a)
    const two = seats.get(b)
    return (
      one !== undefined && two !== undefined && one.lane === two.lane && one.track === two.track
    )
  }
  const route = (from: string, to: string): Point[] => {
    const a = placed.get(from)
    const b = placed.get(to)
    const seat = seats.get(from)
    if (!a || !b || !seat) return []
    const s = { x: a.x + a.width, y: a.y + a.height / 2 }
    const t = { x: b.x, y: b.y + b.height / 2 }
    const between = [...placed.values()].some(
      (n) =>
        n.id !== a.id && n.id !== b.id && sameRow(n.id, a.id) && n.x >= s.x && n.x + n.width <= t.x,
    )
    if (t.x - s.x >= gap && !(between && sameRow(a.id, b.id))) {
      if (s.y === t.y) return [s, t]
      const top = Math.min(s.y, t.y)
      const bottom = Math.max(s.y, t.y)
      const solid = [...placed.values()].filter((n) => !n.group)
      const clear = (x: number) =>
        !solid.some(
          (n) =>
            n.x - LANE_CLEAR < x &&
            x < n.x + n.width + LANE_CLEAR &&
            n.y < bottom &&
            top < n.y + n.height,
        )
      const stops = [
        s.x + gap / 2,
        ...solid.map((n) => n.x + n.width + gap / 2).sort((x, y) => x - y),
      ].filter((x) => x >= s.x + gap / 2 && x <= t.x - gap / 2)
      const mid = stops.find(clear) ?? s.x + gap / 2
      return [s, { x: mid, y: s.y }, { x: mid, y: t.y }, t]
    }
    const gutter = trackTop(seat) - pad / 2
    return [
      s,
      { x: s.x + LANE_TURN, y: s.y },
      { x: s.x + LANE_TURN, y: gutter },
      { x: t.x - LANE_TURN, y: gutter },
      { x: t.x - LANE_TURN, y: t.y },
      t,
    ]
  }
  const cards: LabelBox[] = [...placed.values()]
    .filter((node) => !node.group)
    .map((node) => ({
      left: node.x - BADGE_ROOM,
      right: node.x + node.width + BADGE_ROOM,
      top: node.y - BADGE_ROOM,
      bottom: node.y + node.height + BADGE_ROOM,
    }))
  const routed = row.edges.map((edge) => {
    const points = route(edge.from, edge.to)
    const first = edge.label && points.length >= 2 ? labelOnPath(points) : null
    if (!edge.label || !first) return { ...edge, points, labelAt: first }
    const text = edge.label
    const clear = (at: Point) => !cards.some((card) => clashes(labelBox(at, text), card))
    if (clear(first)) return { ...edge, points, labelAt: first }
    const spots: Point[] = []
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1] as Point
      const b = points[i] as Point
      for (const stop of LABEL_STOPS)
        spots.push({ x: a.x + (b.x - a.x) * stop, y: a.y + (b.y - a.y) * stop })
    }
    return { ...edge, points, labelAt: spots.find(clear) ?? first }
  })
  const right = Math.max(
    0,
    ...[...placed.values()].map((node) => node.x + node.width),
    ...routed.flatMap((edge) => edge.points.map((point) => point.x)),
  )
  return {
    nodes: row.nodes.map((node) => placed.get(node.id) ?? node),
    edges: routed,
    width: right + gap / 2,
    height: heights.reduce((sum, h) => sum + h, 0),
    vertical: false,
    wrapped: false,
    lanes: order.map((id, index) => ({
      id,
      y: tops[index] as number,
      height: heights[index] as number,
    })),
    labelWidth,
  }
}

export const LANE_MIN_ZOOM = 0.85
export const FIT_FLOOR = 0.5
export const FIT_LONG_ZOOM = 0.85
export const LANE_MIN_FRAME = 140
export const ZOOM_BUTTON_SIZE = 32
export const ZOOM_GAP = 4
export const MAP_MARGIN = 8
export const MAP_WIDTH = 120
export const MAP_HEIGHT = 64
export const ZOOM_PAD_BOTTOM = 8
export const VOICE_ROOM = 72
export const LANE_CONTROLS_FRAME =
  3 * ZOOM_BUTTON_SIZE + 3 * ZOOM_GAP + MAP_MARGIN + MAP_HEIGHT + ZOOM_PAD_BOTTOM + VOICE_ROOM
export const LANE_MIN_HEIGHT = 72

export const laneZoom = (layout: Pick<FlowLayout, 'width'>, width: number): number =>
  Math.max(LANE_MIN_ZOOM, Math.min(1, width / Math.max(layout.width, 1)))

export function readableFit(
  bounds: { x: number; y: number; width: number; height: number },
  width: number,
  height: number,
  pad = FIT_PADDING,
): { x: number; y: number; zoom: number } {
  const scale = 1 + pad
  const whole = Math.min(
    1,
    width / Math.max(1, bounds.width * scale),
    height / Math.max(1, bounds.height * scale),
  )
  if (whole >= FIT_FLOOR) {
    return {
      zoom: whole,
      x: (width - bounds.width * whole) / 2 - bounds.x * whole,
      y: (height - bounds.height * whole) / 2 - bounds.y * whole,
    }
  }
  const byHeight = height / Math.max(1, bounds.height * scale)
  const zoom = Math.min(FIT_LONG_ZOOM, Math.max(FIT_FLOOR, byHeight))
  const room = Math.max(0, (height - bounds.height * zoom) / 2)
  return { zoom, x: -bounds.x * zoom + 16, y: room - bounds.y * zoom }
}

export const LANE_FIT_GAP = 16

export function laneFit(
  bounds: { x: number; y: number; width: number; height: number },
  width: number,
  height: number,
): { x: number; y: number; zoom: number } {
  const whole = width / Math.max(1, bounds.width + 2 * LANE_FIT_GAP)
  if (whole >= FIT_FLOOR) {
    const zoom = Math.min(1, whole)
    return { x: (width - bounds.width * zoom) / 2 - bounds.x * zoom, y: 0 - bounds.y * zoom, zoom }
  }
  const byHeight = height / Math.max(1, bounds.height)
  const zoom = Math.min(FIT_LONG_ZOOM, Math.max(FIT_FLOOR, byHeight))
  return { x: -bounds.x * zoom + LANE_FIT_GAP, y: 0 - bounds.y * zoom, zoom }
}

export function scrollToShow(input: {
  cardTop: number
  footerBottom: number
  viewBottom: number
  gap: number
  keepTop: number
}): number {
  const below = input.footerBottom + input.gap - input.viewBottom
  if (below <= 0) return 0
  return Math.max(0, Math.min(below, input.cardTop - input.keepTop))
}

export function cardSide(
  left: number,
  right: number,
  width: number,
  card: number,
  edge: number,
): 'start' | 'center' | 'end' {
  const over = (x: number) => Math.max(0, -x) + Math.max(0, x + card + edge - width)
  const sides = [
    ['start', left],
    ['end', right - card],
    ['center', (left + right - card) / 2],
  ] as const
  return sides.reduce((best, side) => (over(side[1]) < over(best[1]) ? side : best))[0]
}

export function frameHeight(
  layout: FlowLayout,
  width: number,
  narrow: boolean,
  compact = false,
): number {
  const fit = Math.min(1, Math.max(width - 24, 1) / Math.max(layout.width, 1))
  if (compact && !narrow && layout.lanes)
    return Math.max(
      LANE_MIN_FRAME,
      LANE_CONTROLS_FRAME,
      Math.ceil(layout.height * laneZoom(layout, width)),
    )
  if (compact && !narrow)
    return Math.ceil(
      Math.min(
        layout.height * Math.min(1, (width - 40) / Math.max(layout.width, 1)) + 40,
        MAX_FRAME,
      ),
    )
  return Math.round(
    narrow
      ? Math.min(Math.max(240, layout.height * narrowZoom(width, layout.width) + 56), MAX_FRAME)
      : Math.min(
          Math.max(260, layout.height * fit + 64),
          layout.vertical || layout.wrapped || layout.lanes ? MAX_FRAME : 640,
        ),
  )
}

export function viewScale(layout: FlowLayout, width: number): number {
  const pad = 1 + FIT_PADDING
  return Math.min(
    1,
    width / (Math.max(layout.width, 1) * pad),
    frameHeight(layout, width, false) / (Math.max(layout.height, 1) * pad),
  )
}

interface Band {
  left: number
  right: number
  top: number
  bottom: number
  dy: number
}

function columnsOf(roots: readonly PlacedNode[]): { right: number; ids: string[]; left: number }[] {
  const columns: { left: number; right: number; ids: string[] }[] = []
  for (const node of [...roots].sort((a, b) => a.x - b.x)) {
    const last = columns[columns.length - 1]
    if (last && node.x < last.right) {
      last.right = Math.max(last.right, node.x + node.width)
      last.ids.push(node.id)
    } else columns.push({ left: node.x, right: node.x + node.width, ids: [node.id] })
  }
  return columns
}

type Column = { left: number; right: number; ids: string[] }

function keepUnitsWhole(
  columns: Column[],
  roots: readonly PlacedNode[],
  edges: readonly PlacedEdge[] = [],
  room = Infinity,
): Column[] {
  const unitOf = new Map(
    roots.flatMap((node) => (node.unit ? [[node.id, node.unit] as const] : [])),
  )
  const reach = new Map<string, [number, number]>()
  const columnOfId = new Map<string, number>()
  columns.forEach((column, index) => {
    for (const id of column.ids) {
      columnOfId.set(id, index)
      const unit = unitOf.get(id)
      if (!unit) continue
      const [lo, hi] = reach.get(unit) ?? [index, index]
      reach.set(unit, [Math.min(lo, index), Math.max(hi, index)])
    }
  })
  for (const edge of edges) {
    const from = columnOfId.get(edge.from)
    const to = columnOfId.get(edge.to)
    if (from === undefined || to === undefined || to >= from) continue
    const span = (columns[from] as Column).right - (columns[to] as Column).left
    if (span <= room) reach.set(`back:${edge.id}`, [to, from])
  }
  const out: Column[] = []
  for (let i = 0; i < columns.length; i++) {
    let end = i
    for (let again = true; again;) {
      again = false
      for (const [lo, hi] of reach.values()) {
        if (lo <= end && hi > end) {
          end = hi
          again = true
        }
      }
    }
    const group = columns.slice(i, end + 1)
    out.push({
      left: (columns[i] as Column).left,
      right: Math.max(...group.map((column) => column.right)),
      ids: group.flatMap((column) => column.ids),
    })
    i = end
  }
  return out
}

export function foldRows(row: FlowLayout, width: number): FlowLayout {
  const roots = row.nodes.filter((node) => node.parent === undefined)
  if (row.vertical || row.width <= width) return row
  const room = width - 2 * FOLD_EDGE
  const bands: Band[] = []
  const bandOf = new Map<string, number>()
  for (const column of keepUnitsWhole(columnsOf(roots), roots, row.edges, room)) {
    const current = bands[bands.length - 1]
    if (current && column.right - current.left <= room) current.right = column.right
    else
      bands.push({
        left: column.left,
        right: column.right,
        top: Infinity,
        bottom: -Infinity,
        dy: 0,
      })
    for (const id of column.ids) bandOf.set(id, bands.length - 1)
  }
  if (bands.length < 2) return row
  const grow = (index: number, y1: number, y2: number) => {
    const band = bands[index] as Band
    band.top = Math.min(band.top, y1)
    band.bottom = Math.max(band.bottom, y2)
  }
  for (const node of roots) grow(bandOf.get(node.id) as number, node.y, node.y + node.height)
  const crossing = row.edges.filter((edge) => {
    const a = bandOf.get(edge.from)
    const b = bandOf.get(edge.to)
    if (a === undefined || b === undefined || edge.points.length < 2) return false
    if (a !== b) return true
    for (const point of edge.points) grow(a, point.y, point.y)
    return false
  })
  const gapsOf = (edge: PlacedEdge): number[] => {
    const from = bandOf.get(edge.from) as number
    const to = bandOf.get(edge.to) as number
    if (to < from) return [from, Math.max(0, to - 1)]
    return to > from + 1 ? [from, to - 1] : [Math.max(0, to - 1)]
  }
  const tracks = new Map<number, PlacedEdge[]>()
  for (const edge of crossing)
    for (const gap of gapsOf(edge)) tracks.set(gap, [...(tracks.get(gap) ?? []), edge])
  const offset = new Map<string, number>()
  const spread = new Map<number, number>()
  for (const [gap, lane] of tracks) {
    let at = 0
    lane.forEach((edge, i) => {
      if (i > 0) at += edge.label || lane[i - 1]?.label ? LABEL_TRACK : TRACK
      offset.set(`${gap}:${edge.id}`, at)
    })
    spread.set(gap, at)
  }
  const gapHeight = (index: number) => ROW_GAP + (spread.get(index) ?? 0)
  let cursor = FOLD_MARGIN
  bands.forEach((band, index) => {
    band.dy = cursor - band.top
    cursor = band.bottom + band.dy + gapHeight(index)
  })
  const height =
    cursor - (tracks.has(bands.length - 1) ? 0 : gapHeight(bands.length - 1)) + FOLD_MARGIN
  const shift = (index: number, point: Point): Point => {
    const band = bands[index] as Band
    return { x: point.x - band.left + FOLD_EDGE, y: point.y + band.dy }
  }
  const trackY = (gap: number, edge: PlacedEdge): number => {
    const over = bands[gap] as Band
    const middle = over.bottom + over.dy + gapHeight(gap) / 2
    return middle - (spread.get(gap) ?? 0) / 2 + (offset.get(`${gap}:${edge.id}`) ?? 0)
  }
  const span = Math.max(...bands.map((band) => band.right - band.left))
  const rails = crossing.filter((edge) => gapsOf(edge).length > 1)
  const nodes = row.nodes.map((node) => {
    const index = bandOf.get(node.id)
    return index === undefined ? node : { ...node, ...shift(index, node) }
  })
  const edges = row.edges.map((edge): PlacedEdge => {
    const a = bandOf.get(edge.from)
    const b = bandOf.get(edge.to)
    if (a === undefined || b === undefined || edge.points.length < 2) return edge
    if (a === b) {
      const points = edge.points.map((point) => shift(a, point))
      return { ...edge, points, labelAt: edge.labelAt ? shift(a, edge.labelAt) : null }
    }
    const gaps = gapsOf(edge)
    const last = gaps[gaps.length - 1] as number
    const lane = tracks.get(last) as PlacedEdge[]
    const y = trackY(last, edge)
    const start = shift(a, edge.points[0] as Point)
    const end = shift(b, edge.points[edge.points.length - 1] as Point)
    const step = JOG + Math.min(lane.indexOf(edge), 1) * TRACK
    const out = start.x + step
    const into = end.x - step
    const rail = FOLD_EDGE + span + JOG + rails.indexOf(edge) * TRACK
    const from = gaps.length > 1 ? rail : out
    const lead =
      gaps.length > 1
        ? [
            { x: out, y: trackY(gaps[0] as number, edge) },
            { x: rail, y: trackY(gaps[0] as number, edge) },
            { x: rail, y },
          ]
        : [{ x: out, y }]
    const points = [
      start,
      { x: out, y: start.y },
      ...lead,
      { x: into, y },
      { x: into, y: end.y },
      end,
    ]
    const labelled = lane.filter((other) => other.label)
    const share = (labelled.indexOf(edge) + 1) / (labelled.length + 1)
    const labelAt = { x: Math.min(from, into) + Math.abs(from - into) * share, y }
    return { ...edge, points, labelAt: edge.label ? labelAt : null }
  })
  return { nodes, edges, width: span + 2 * FOLD_EDGE, height, vertical: false, wrapped: true }
}

export function layoutKey(nodes: readonly FlowNodeSpec[], edges: readonly FlowEdgeSpec[]): string {
  return [
    nodes
      .map(
        (n) =>
          `${n.id}|${n.shape}|${n.glyph}|${n.parent ?? ''}|${n.branches ? 1 : 0}|${n.scope ?? ''}|${n.unit ?? ''}|${nodeSize(n, false)[1]}|${chipWidth(n.title)}`,
      )
      .join(';'),
    edges.map((e) => `${e.from}>${e.to}|${e.label ?? ''}`).join(';'),
  ].join('#')
}

export function edgeTitles(edges: readonly FlowEdgeSpec[]): Map<string, string | undefined> {
  return new Map(edges.map((edge, index) => [`e${index}`, edge.title || edge.label]))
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

export function pointAlong(points: readonly Point[], fraction: number): Point {
  const first = points[0]
  if (!first) return { x: 0, y: 0 }
  const lengths = points
    .slice(1)
    .map((p, i) => Math.hypot(p.x - (points[i] as Point).x, p.y - (points[i] as Point).y))
  let left = lengths.reduce((sum, length) => sum + length, 0) * fraction
  for (const [i, length] of lengths.entries()) {
    const a = points[i] as Point
    const b = points[i + 1] as Point
    if (left <= length && length > 0) {
      const t = left / length
      return { x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t }
    }
    left -= length
  }
  return points[points.length - 1] as Point
}

export function insertPoint(
  points: readonly Point[],
  label?: { at: Point; text: string } | null,
): Point {
  const middle = pointAlong(points, 0.5)
  if (!label) return middle
  const reach = labelSize(label.text)[0] / 2 + INSERT_CLEAR
  const clear = (p: Point) =>
    Math.abs(p.x - label.at.x) > reach || Math.abs(p.y - label.at.y) > INSERT_CLEAR + 10
  return [middle, pointAlong(points, 0.8), pointAlong(points, 0.2)].find(clear) ?? middle
}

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
  const inset = layout.lanes ? (layout.labelWidth ?? 0) * zoom : 0
  const lowest = 12 + inset - focus.x * zoom
  const highest = availableWidth - 12 - (focus.x + focus.width) * zoom
  return { x: Math.min(highest, Math.max(lowest, centred)), y: 24, zoom }
}

export function marksStatus(status: FlowStatus): boolean {
  return !status.finished && !status.skipped
}

export function usedLanes(
  nodes: readonly FlowNodeSpec[],
  lanes: readonly FlowLane[] | undefined,
): FlowLane[] {
  const used = new Set(
    nodes
      .filter((spec) => spec.shape !== 'group' && spec.shape !== 'slot')
      .map((spec) => spec.lane),
  )
  return (lanes ?? []).filter((lane) => used.has(lane.id))
}

export function readingOrder(nodes: readonly FlowNodeSpec[]): Map<string, number> {
  const ids = new Set(nodes.map((spec) => spec.id))
  const kids = new Map<string, FlowNodeSpec[]>()
  for (const spec of nodes) {
    const key = spec.parent !== undefined && ids.has(spec.parent) ? spec.parent : ''
    kids.set(key, [...(kids.get(key) ?? []), spec])
  }
  const out = new Map<string, number>()
  const visit = (key: string) => {
    for (const spec of kids.get(key) ?? []) {
      if (out.has(spec.id)) continue
      out.set(spec.id, out.size)
      visit(spec.id)
    }
  }
  visit('')
  return out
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

export function absolutize(nodes: readonly PlacedNode[]): PlacedNode[] {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const memo = new Map<string, Point>()
  const origin = (node: PlacedNode): Point => {
    const hit = memo.get(node.id)
    if (hit) return hit
    const parent = node.parent ? byId.get(node.parent) : undefined
    const base = parent ? origin(parent) : { x: 0, y: 0 }
    const at = { x: base.x + node.x, y: base.y + node.y }
    memo.set(node.id, at)
    return at
  }
  return nodes.map((node) => {
    const at = origin(node)
    return { ...node, x: at.x, y: at.y }
  })
}

export interface Box {
  x: number
  y: number
  width: number
  height: number
}

export function handleAt(box: Box, out: boolean, vertical: boolean): Point {
  if (vertical) return { x: box.x + box.width / 2, y: out ? box.y + box.height : box.y }
  return { x: out ? box.x + box.width : box.x, y: box.y + box.height / 2 }
}

export interface DropZone {
  id: string
  edges: readonly string[]
  lines: readonly (readonly Point[])[]
  boxes: readonly Box[]
}

export function dropZones(
  layout: FlowLayout,
  edges: readonly FlowEdgeSpec[],
  allowed: ReadonlySet<string>,
): DropZone[] {
  const boxes = new Map(absolutize(layout.nodes).map((node) => [node.id, node]))
  const zones = new Map<string, { edges: string[]; lines: (readonly Point[])[]; boxes: Box[] }>()
  const zone = (id: string) => {
    const found = zones.get(id) ?? { edges: [], lines: [], boxes: [] }
    zones.set(id, found)
    return found
  }
  for (const id of allowed) {
    const box = boxes.get(id)
    if (box) zone(id).boxes.push(box)
  }
  layout.edges.forEach((edge, index) => {
    const id = edges[index]?.insert?.id ?? edge.to
    if (!allowed.has(id)) return
    const from = boxes.get(edge.from)
    const to = boxes.get(edge.to)
    const line =
      edge.points.length >= 2
        ? edge.points
        : from && to
          ? [handleAt(from, true, layout.vertical), handleAt(to, false, layout.vertical)]
          : null
    const entry = zone(id)
    entry.edges.push(edge.id)
    if (line) entry.lines.push(line)
  })
  return [...zones].map(([id, entry]) => ({ id, ...entry }))
}

function segmentDistance(p: Point, a: Point, b: Point): number {
  const dx = b.x - a.x
  const dy = b.y - a.y
  const length = dx * dx + dy * dy
  const t =
    length === 0 ? 0 : Math.max(0, Math.min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / length))
  return Math.hypot(p.x - (a.x + t * dx), p.y - (a.y + t * dy))
}

function boxDistance(p: Point, box: Box): number {
  const dx = Math.max(box.x - p.x, 0, p.x - (box.x + box.width))
  const dy = Math.max(box.y - p.y, 0, p.y - (box.y + box.height))
  return Math.hypot(dx, dy)
}

export function nearestDrop(
  zones: readonly DropZone[],
  point: Point,
  reach: number,
): string | null {
  let best: string | null = null
  let closest = reach
  for (const zone of zones) {
    const distances = [
      ...zone.boxes.map((box) => boxDistance(point, box)),
      ...zone.lines.flatMap((line) =>
        line.slice(1).map((end, index) => segmentDistance(point, line[index] as Point, end)),
      ),
    ]
    for (const distance of distances) {
      if (distance > closest || (best !== null && distance === closest)) continue
      closest = distance
      best = zone.id
    }
  }
  return best
}
