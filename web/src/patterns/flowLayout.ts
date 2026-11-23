import type { ELK as ElkApi, ElkNode, LayoutOptions } from 'elkjs/lib/elk-api'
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
  logo?: string
  parent?: string
  href?: string
  openable?: boolean
  branches?: boolean
  lane?: string
}

export interface FlowLane {
  id: string
  label: string
}

export interface FlowEdgeSpec {
  reference?: boolean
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
  anchor?: boolean
  lane?: string
}

export interface PlacedLane {
  id: string
  label: string
  y: number
  height: number
}

export interface PlacedBracket {
  group: string
  x: number
  y: number
  width: number
  height: number
  head: boolean
}

export interface PlacedRail {
  group: string
  x: number
  y1: number
  y2: number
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
  lanes?: PlacedLane[]
  brackets?: PlacedBracket[]
  rails?: PlacedRail[]
}

export const NARROW_PX = 640
export const SHRINK_TO_STACK = 0.72
export const GROW_BACK_TO_ROW = 0.9
export const MAX_FLOW_NODES = 402
export const LANES_STACK_AT = 3
export const LANES_STACK_BACK = 2.7
export const SLOT_SIZE = 32

const GROUP_PADDING = '[top=38,left=16,bottom=16,right=16]'
const EMPTY_GROUP = { width: 200, height: 84 }

const CARD_FRAME = 22
const CARD_TITLE = 36
const CARD_LINE = 17

export function cardHeight(spec: Pick<FlowNodeSpec, 'kindLabel' | 'lane' | 'detail'>): number {
  const kind = spec.kindLabel || spec.lane ? CARD_LINE : 0
  return CARD_FRAME + CARD_TITLE + kind + (spec.detail ? CARD_LINE : 0)
}

export function nodeSize(
  spec: Pick<FlowNodeSpec, 'shape' | 'kindLabel' | 'lane' | 'detail'>,
  narrow: boolean,
): [number, number] {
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
  lanes = false,
): boolean {
  if (availableWidth < NARROW_PX) return true
  if (lanes) {
    if (rowWidth === null || rowWidth <= 0) return false
    return rowWidth > availableWidth * (current ? LANES_STACK_BACK : LANES_STACK_AT)
  }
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
  lanes?: readonly FlowLane[],
): Promise<FlowLayout> {
  const result = await (await engine()).layout(buildElkGraph(nodes, edges, vertical, narrow))
  const base = readElkResult(result, nodes, edges, vertical, narrow)
  return lanes ? placeLanes(base, nodes, edges, lanes) : base
}

export function layoutKey(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  lanes: readonly FlowLane[] | undefined,
): string {
  return [
    nodes
      .map(
        (n) =>
          `${n.id}|${n.shape}|${n.glyph}|${n.parent ?? ''}|${n.lane ?? ''}|${n.branches ? 1 : 0}|${nodeSize(n, false)[1]}`,
      )
      .join(';'),
    edges.map((e) => `${e.from}>${e.to}|${e.label ?? ''}`).join(';'),
    (lanes ?? []).map((l) => `${l.id}=${l.label}`).join(','),
  ].join('#')
}

export function edgeTitles(edges: readonly FlowEdgeSpec[]): Map<string, string | undefined> {
  return new Map(edges.map((edge, index) => [`e${index}`, edge.title || edge.label]))
}

export function captionFor(kind: string | undefined, lane: string | undefined): string {
  if (!lane) return kind ?? ''
  if (!kind) return lane
  const a = kind.toLowerCase()
  const b = lane.toLowerCase()
  return a === b || `${a}s` === b || `${b}s` === a ? kind : `${kind} · ${lane}`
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

export function slotLanes(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
): Map<string, string | undefined> {
  const specs = new Map(nodes.map((spec) => [spec.id, spec]))
  const outs = new Map<string, string[]>()
  const ins = new Map<string, string[]>()
  for (const edge of edges) {
    if (edge.reference) continue
    outs.set(edge.from, [...(outs.get(edge.from) ?? []), edge.to])
    ins.set(edge.to, [...(ins.get(edge.to) ?? []), edge.from])
  }
  const reach = (start: string, links: ReadonlyMap<string, string[]>): string | undefined => {
    const seen = new Set([start])
    const queue = [...(links.get(start) ?? [])]
    for (let id = queue.shift(); id !== undefined; id = queue.shift()) {
      if (seen.has(id)) continue
      seen.add(id)
      const spec = specs.get(id)
      if (spec?.shape === 'slot') queue.push(...(links.get(id) ?? []))
      else if (spec && spec.shape !== 'group' && spec.lane !== undefined) return spec.lane
    }
    return undefined
  }
  const out = new Map<string, string | undefined>()
  for (const spec of nodes) {
    if (spec.shape === 'slot')
      out.set(spec.id, spec.lane ?? reach(spec.id, outs) ?? reach(spec.id, ins))
  }
  return out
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

export const LANE_LABEL_W = 116
export const LANE_PAD = 14
export const ANCHOR_SIZE = 10
const LANE_TAIL = 28
const LANE_SLOT = 12
const LANE_TRACK = 12
const LANE_GAP = 26
const LANE_MIN_BAND = 92
const LANE_PAD_TOP = 20
const LANE_PAD_BOTTOM = 14
export const BRACKET_HEADER = 40
const BRACKET_FOOT = 10
const ROW_TRACK = 10
const LABEL_MAX = 34
const SPREAD_STEP = 24
const STUB = 6
const EXIT_RISE = 10
const EXIT_CLEAR = 34

interface Entry {
  id: string
  kind: 'card' | 'S' | 'J'
  group?: string
  w: number
  h: number
  oy: number
  order: number
  value: number
  lane: number
  x: number
  y: number
  topo: number
}

interface Link {
  id: string
  from: string
  to: string
  label?: string
  title?: string
  draw: boolean
  back: boolean
}

type Mode = 'same' | 'long' | 'back'

interface Plan {
  link: Link
  mode: Mode
  straight: boolean
  ge: number
  gb: number
  row: number
  sy: number
  ty: number
  ry: number
  stubX: number
  exit?: 'top' | 'bottom'
  segE?: Seg
  segB?: Seg
}

interface Seg {
  gutter: number
  a: number
  b: number
  track: number
}

const clipLabel = (text: string): string =>
  text.length > LABEL_MAX ? `${text.slice(0, LABEL_MAX - 1).trimEnd()}…` : text

function assignTracks(items: { a: number; b: number }[]): number[] {
  const order = items
    .map((_, i) => i)
    .sort((p, q) => {
      const x = items[p] as { a: number; b: number }
      const y = items[q] as { a: number; b: number }
      return x.a - y.a || x.b - y.b || p - q
    })
  const ends: number[] = []
  const out: number[] = Array.from<number>({ length: items.length }).fill(0)
  for (const index of order) {
    const item = items[index] as { a: number; b: number }
    let track = ends.findIndex((end) => end + 4 < item.a)
    if (track < 0) {
      track = ends.length
      ends.push(item.b)
    } else ends[track] = item.b
    out[index] = track
  }
  return out
}

const dedupe = (points: Point[]): Point[] =>
  points.filter(
    (p, i) => i === 0 || p.x !== (points[i - 1] as Point).x || p.y !== (points[i - 1] as Point).y,
  )

export function occupiedLanes(
  nodes: readonly FlowNodeSpec[],
  lanes: readonly FlowLane[] | undefined,
): Set<number> {
  const used = new Set<number>()
  if (!lanes) return used
  const laneIndex = new Map(lanes.map((lane, i) => [lane.id, i]))
  for (const spec of nodes) {
    const i = spec.lane === undefined ? undefined : laneIndex.get(spec.lane)
    if (i !== undefined && spec.shape !== 'group' && spec.shape !== 'slot') used.add(i)
  }
  return used
}

export function placeLanes(
  base: FlowLayout,
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  lanes: readonly FlowLane[] | undefined,
): FlowLayout {
  if (!lanes || lanes.length === 0 || base.vertical) return base
  const laneIndex = new Map(lanes.map((lane, i) => [lane.id, i]))
  const used = occupiedLanes(nodes, lanes)
  const occ = [...used].sort((a, b) => a - b)
  if (occ.length < 2) return base
  const occIndex = new Map(occ.map((laneDef, i) => [laneDef, i]))
  const laneCount = occ.length
  const mid = Math.floor((laneCount - 1) / 2)
  const slotLane = slotLanes(nodes, edges)
  const cardHeights = new Map<string | undefined, number>()
  for (const spec of nodes) {
    if (
      spec.shape === 'slot' ||
      spec.shape === 'group' ||
      spec.shape === 'pill' ||
      spec.shape === 'end'
    )
      continue
    const height = nodeSize(spec, false)[1]
    for (const key of [spec.lane, undefined])
      cardHeights.set(key, Math.max(cardHeights.get(key) ?? 0, height))
  }

  const kids = new Map<string, string[]>()
  for (const spec of nodes) {
    if (spec.parent) kids.set(spec.parent, [...(kids.get(spec.parent) ?? []), spec.id])
  }
  const specs = new Map(nodes.map((spec) => [spec.id, spec]))
  const isGroup = (id: string) => specs.get(id)?.shape === 'group' && kids.has(id)
  const entryOf = (id: string) => (isGroup(id) ? `S:${id}` : id)
  const exitOf = (id: string) => (isGroup(id) ? `J:${id}` : id)
  const abs = new Map(absolutize(base.nodes).map((n) => [n.id, n]))

  const entries: Entry[] = []
  const byId = new Map<string, Entry>()
  const push = (entry: Entry) => {
    entries.push(entry)
    byId.set(entry.id, entry)
  }
  for (const spec of nodes) {
    const blank = {
      w: 0,
      h: 0,
      oy: 0,
      order: entries.length,
      value: 0,
      lane: -1,
      x: 0,
      y: 0,
      topo: 0,
    }
    if (isGroup(spec.id)) {
      push({ ...blank, id: `S:${spec.id}`, kind: 'S', group: spec.id })
      push({ ...blank, id: `J:${spec.id}`, kind: 'J', group: spec.id, order: entries.length })
      continue
    }
    const placed = abs.get(spec.id)
    const [dw, dh] = nodeSize(spec, false)
    const own = spec.shape === 'slot' ? slotLane.get(spec.id) : spec.lane
    const laneDef = own === undefined ? undefined : laneIndex.get(own)
    push({
      ...blank,
      id: spec.id,
      kind: 'card',
      w: placed?.width || dw,
      h:
        spec.shape === 'slot'
          ? (cardHeights.get(own) ?? cardHeights.get(undefined) ?? cardHeight(spec))
          : placed?.height || dh,
      oy: (placed?.y ?? 0) + (placed?.height ?? dh) / 2,
      lane: laneDef === undefined ? -1 : (occIndex.get(laneDef) ?? -1),
    })
  }

  const links: Link[] = []
  edges.forEach((edge, index) => {
    if (!byId.has(entryOf(edge.to)) || !byId.has(exitOf(edge.from))) return
    links.push({
      id: `e${index}`,
      from: exitOf(edge.from),
      to: entryOf(edge.to),
      label: edge.label ? clipLabel(edge.label) : undefined,
      title: edge.title || edge.label,
      draw: true,
      back: false,
    })
  })

  let outs = new Map<string, Link[]>()
  let ins = new Map<string, Link[]>()
  const index = () => {
    outs = new Map()
    ins = new Map()
    for (const link of links) {
      outs.set(link.from, [...(outs.get(link.from) ?? []), link])
      ins.set(link.to, [...(ins.get(link.to) ?? []), link])
    }
  }
  const sortTopologically = (): string[] => {
    const post: string[] = []
    const state = new Map<string, number>()
    const visit = (id: string) => {
      state.set(id, 1)
      for (const link of outs.get(id) ?? []) {
        if (link.back) continue
        const seen = state.get(link.to)
        if (seen === 1) link.back = true
        else if (seen === undefined) visit(link.to)
      }
      state.set(id, 2)
      post.push(id)
    }
    for (const entry of entries) if (!state.has(entry.id)) visit(entry.id)
    return post.reverse()
  }
  index()
  sortTopologically()
  const hasEntry = (child: string) => links.some((l) => l.to === entryOf(child) && !l.back)
  const hasExit = (child: string) => links.some((l) => l.from === exitOf(child) && !l.back)
  for (const [group, children] of kids) {
    if (!isGroup(group)) continue
    for (const child of children) {
      if (!hasEntry(child))
        links.push({
          id: `s:${group}:${child}`,
          from: `S:${group}`,
          to: entryOf(child),
          draw: true,
          back: false,
        })
      const tail = !hasExit(child) && specs.get(child)?.shape !== 'end'
      links.push({
        id: `j:${group}:${child}`,
        from: exitOf(child),
        to: `J:${group}`,
        draw: tail,
        back: false,
      })
    }
  }
  index()
  const topo = sortTopologically()
  topo.forEach((id, i) => {
    ;(byId.get(id) as Entry).topo = i
  })
  const after = (entry: Entry) => (entry.kind === 'card' ? entry.value + 1 : entry.value)
  for (const id of topo) {
    const entry = byId.get(id) as Entry
    let value = 0
    for (const link of ins.get(id) ?? []) {
      if (!link.back) value = Math.max(value, after(byId.get(link.from) as Entry))
    }
    entry.value = value
  }
  const cards = entries.filter((e) => e.kind === 'card')

  const memberCards = (group: string): Entry[] =>
    (kids.get(group) ?? []).flatMap((child) =>
      isGroup(child) ? memberCards(child) : [byId.get(child) as Entry],
    )
  for (const spec of nodes) {
    if (!isGroup(spec.id)) continue
    const members = memberCards(spec.id)
    const first = Math.min(...members.filter((m) => m.lane >= 0).map((m) => m.lane))
    if (Number.isFinite(first)) for (const m of members) if (m.lane < 0) m.lane = first
  }

  const lanedCols = new Set(cards.filter((c) => c.lane >= 0).map((c) => c.value))
  const scaled = new Map(
    cards.map((c) => [c.id, c.lane < 0 && lanedCols.has(c.value) ? c.value + 0.5 : c.value]),
  )
  const distinct = [...new Set(scaled.values())].sort((a, b) => a - b)
  const rank = (x: number) => distinct.filter((v) => v < x).length
  for (const card of cards) card.value = rank(scaled.get(card.id) as number)
  for (const entry of entries) if (entry.kind !== 'card') entry.value = rank(entry.value)
  for (const id of topo) {
    const entry = byId.get(id) as Entry
    if (entry.kind !== 'J') continue
    let value = 0
    for (const link of ins.get(id) ?? []) {
      if (!link.back) value = Math.max(value, after(byId.get(link.from) as Entry))
    }
    entry.value = value
  }
  const columns = Math.max(1, distinct.length)
  const centralRow = cards.some((c) => c.lane < 0)
    ? laneCount >= 2
      ? Math.floor(laneCount / 2)
      : 0
    : -1
  const neutralLane = centralRow - 0.5
  const laneOfEntry = (e: Entry) => (e.lane >= 0 ? e.lane : neutralLane)

  const descendants = (group: string): Entry[] =>
    (kids.get(group) ?? []).flatMap((child) =>
      isGroup(child) ? descendants(child) : [byId.get(child) as Entry],
    )
  const groups = nodes.filter((n) => isGroup(n.id)).map((n) => n.id)
  const groupLanes = new Map<string, number[]>()
  for (const group of groups) {
    const set = [
      ...new Set(
        descendants(group)
          .map((c) => c.lane)
          .filter((l) => l >= 0),
      ),
    ].sort((a, b) => a - b)
    groupLanes.set(group, set.length > 0 ? set : [mid])
  }
  for (const entry of entries) {
    if (entry.kind !== 'card')
      entry.lane = (groupLanes.get(entry.group as string) as number[])[0] as number
  }

  const planFor = (link: Link): Plan => {
    const from = byId.get(link.from) as Entry
    const to = byId.get(link.to) as Entry
    const ge = after(from)
    const gb = to.value
    const mode: Mode = link.back || ge > gb ? 'back' : ge === gb ? 'same' : 'long'
    const straight = mode === 'same' && (from.kind === 'S' || to.kind === 'J')
    let row = 0
    if (mode !== 'same') {
      const fa = laneOfEntry(from)
      const fb = laneOfEntry(to)
      if (mode === 'back') row = laneCount
      else row = fa > fb ? Math.ceil(fa) : Math.floor(fa) + 1
    }
    return { link, mode, straight, ge, gb, row, sy: 0, ty: 0, ry: 0, stubX: 0 }
  }
  const plans = links.filter((l) => l.draw).map(planFor)

  const trackBound = Array.from<number>({ length: columns + 1 }).fill(0)
  const labelW = Array.from<number>({ length: columns + 1 }).fill(0)
  const labelled = Array.from<number>({ length: columns + 1 }).fill(0)
  const rowCount = Array.from<number>({ length: laneCount + 1 }).fill(0)
  for (const plan of plans) {
    if (plan.mode === 'same') {
      if (!plan.straight) trackBound[plan.ge] = (trackBound[plan.ge] as number) + 1
    } else {
      trackBound[plan.ge] = (trackBound[plan.ge] as number) + 1
      trackBound[plan.gb] = (trackBound[plan.gb] as number) + 1
      rowCount[plan.row] = (rowCount[plan.row] as number) + 1
    }
    if (plan.link.label) {
      labelW[plan.ge] = Math.max(labelW[plan.ge] as number, labelSize(plan.link.label)[0])
      labelled[plan.ge] = (labelled[plan.ge] as number) + 1
    }
  }
  const stubW = labelled.map((count) => (count >= 2 ? STUB * count : 0))
  const slotsJ = Array.from({ length: columns + 1 }, () => [] as Entry[])
  const slotsS = Array.from({ length: columns + 1 }, () => [] as Entry[])
  for (const entry of [...entries].sort((a, b) => a.topo - b.topo)) {
    if (entry.kind === 'J') (slotsJ[entry.value] as Entry[]).push(entry)
    if (entry.kind === 'S') (slotsS[entry.value] as Entry[]).push(entry)
  }

  const gutter = (g: number) =>
    2 * LANE_PAD +
    ((slotsJ[g] as Entry[]).length + (slotsS[g] as Entry[]).length) * LANE_SLOT +
    (trackBound[g] as number) * LANE_TRACK +
    (labelW[g] as number) +
    (stubW[g] as number) +
    (g === 0 ? LANE_LABEL_W : 0) +
    (g === columns ? LANE_TAIL : 0)
  const colW = Array.from<number>({ length: columns }).fill(0)
  for (const card of cards) colW[card.value] = Math.max(colW[card.value] as number, card.w)
  const gl = Array.from<number>({ length: columns + 1 }).fill(0)
  const gr = Array.from<number>({ length: columns + 1 }).fill(0)
  for (let g = 0; g <= columns; g++) {
    gr[g] = (gl[g] as number) + gutter(g)
    if (g < columns) gl[g + 1] = (gr[g] as number) + (colW[g] as number)
  }
  const width = gr[columns] as number
  for (const card of cards) card.x = gr[card.value] as number
  for (let g = 0; g <= columns; g++) {
    ;(slotsJ[g] as Entry[]).forEach((e, i) => {
      e.x = (gl[g] as number) + LANE_PAD + (i + 0.5) * LANE_SLOT
    })
    const list = slotsS[g] as Entry[]
    list.forEach((e, i) => {
      e.x = (gr[g] as number) - LANE_PAD - (list.length - i - 0.5) * LANE_SLOT
    })
  }

  const zoneLeft = (g: number) =>
    (gl[g] as number) + LANE_PAD + (slotsJ[g] as Entry[]).length * LANE_SLOT
  const zoneRight = (g: number) =>
    (gr[g] as number) - LANE_PAD - (slotsS[g] as Entry[]).length * LANE_SLOT
  const stackHeight = (list: readonly Entry[]) =>
    list.reduce((sum, c) => sum + c.h, 0) + LANE_GAP * Math.max(0, list.length - 1)
  const neutralStacks = new Map<number, Entry[]>()
  for (const card of [...cards].sort((p, q) => p.oy - q.oy || p.order - q.order)) {
    if (card.lane < 0)
      neutralStacks.set(card.value, [...(neutralStacks.get(card.value) ?? []), card])
  }
  const neutralH = Math.max(0, ...[...neutralStacks.values()].map(stackHeight))
  const tracksPart = (r: number) =>
    (rowCount[r] as number) > 0 ? 14 + ROW_TRACK * (rowCount[r] as number) : 14
  const rowH = (r: number): number => {
    const count = rowCount[r] as number
    if (r === centralRow) return tracksPart(r) + 6 + neutralH + 14
    if (r === 0) return 12
    if (r === laneCount) return count > 0 ? 24 + ROW_TRACK * count : 14
    return count > 0 ? 14 + ROW_TRACK * count : 28
  }

  interface Block {
    entry?: Entry
    group?: string
    kids: Block[]
    lo: number
    hi: number
    oy: number
    order: number
    h: number
    rel: number
    y: number
  }
  const topIds = nodes.filter((n) => !n.parent || !specs.has(n.parent)).map((n) => n.id)
  const blocksIn = (lane: number, ids: readonly string[]): Block[] =>
    ids.flatMap((id): Block[] => {
      if (isGroup(id)) {
        const sub = blocksIn(lane, kids.get(id) as string[])
        if (sub.length === 0) return []
        const lo = (byId.get(`S:${id}`) as Entry).value
        const hi = Math.max(lo, (byId.get(`J:${id}`) as Entry).value - 1)
        return [
          {
            group: id,
            kids: sub,
            lo,
            hi,
            oy: Math.min(...sub.map((b) => b.oy)),
            order: Math.min(...sub.map((b) => b.order)),
            h: 0,
            rel: 0,
            y: 0,
          },
        ]
      }
      const entry = byId.get(id)
      if (!entry || entry.lane !== lane) return []
      return [
        {
          entry,
          kids: [],
          lo: entry.value,
          hi: entry.value,
          oy: entry.oy,
          order: entry.order,
          h: entry.h,
          rel: 0,
          y: 0,
        },
      ]
    })
  const pack = (list: Block[]): number => {
    const placed: Block[] = []
    let end = 0
    for (const block of [...list].sort((p, q) => p.oy - q.oy || p.order - q.order)) {
      block.rel = Math.max(
        0,
        ...placed
          .filter((p) => p.lo <= block.hi && block.lo <= p.hi)
          .map((p) => p.rel + p.h + LANE_GAP),
      )
      placed.push(block)
      end = Math.max(end, block.rel + block.h)
    }
    return end
  }
  const measure = (block: Block) => {
    if (block.kids.length === 0) return
    block.kids.forEach(measure)
    block.h = BRACKET_HEADER + pack(block.kids) + BRACKET_FOOT
  }
  const place = (block: Block, y: number) => {
    block.y = y
    if (block.entry) block.entry.y = y
    else for (const kid of block.kids) place(kid, y + BRACKET_HEADER + kid.rel)
  }
  const tops: Block[][] = []
  const contentH = Array.from<number>({ length: laneCount }).fill(0)
  for (let l = 0; l < laneCount; l++) {
    const list = blocksIn(l, topIds)
    list.forEach(measure)
    contentH[l] = pack(list)
    tops.push(list)
  }
  const rowTop = Array.from<number>({ length: laneCount + 1 }).fill(0)
  const laneTop = Array.from<number>({ length: laneCount }).fill(0)
  const bandH = Array.from<number>({ length: laneCount }).fill(0)
  let cursor = 0
  for (let l = 0; l < laneCount; l++) {
    rowTop[l] = cursor
    cursor += rowH(l)
    laneTop[l] = cursor
    bandH[l] = Math.max(LANE_MIN_BAND, LANE_PAD_TOP + (contentH[l] as number) + LANE_PAD_BOTTOM)
    cursor += bandH[l] as number
  }
  rowTop[laneCount] = cursor
  const height = cursor + rowH(laneCount)
  interface Bracket {
    group: string
    lane: number
    y1: number
    y2: number
  }
  const brackets: Bracket[] = []
  const collect = (block: Block, lane: number) => {
    if (!block.group) return
    brackets.push({ group: block.group, lane, y1: block.y, y2: block.y + block.h })
    block.kids.forEach((kid) => collect(kid, lane))
  }
  tops.forEach((list, l) => {
    const room = (bandH[l] as number) - LANE_PAD_TOP - LANE_PAD_BOTTOM
    const origin = (laneTop[l] as number) + LANE_PAD_TOP + (room - (contentH[l] as number)) / 2
    for (const block of list) {
      place(block, origin + block.rel)
      collect(block, l)
    }
  })
  for (const list of neutralStacks.values()) {
    let y = (rowTop[centralRow] as number) + tracksPart(centralRow) + 6
    for (const card of list) {
      card.y = y
      y += card.h + LANE_GAP
    }
  }
  for (const group of groups) {
    const mine = brackets.filter((b) => b.group === group)
    if (mine.length === 0) {
      brackets.push({
        group,
        lane: mid,
        y1: (laneTop[mid] as number) + 8,
        y2: (laneTop[mid] as number) + LANE_MIN_BAND - 8,
      })
    }
    const first = brackets.find((b) => b.group === group) as Bracket
    const dotY = (first.y1 + first.y2) / 2
    for (const id of [`S:${group}`, `J:${group}`]) (byId.get(id) as Entry).y = dotY
  }

  const startOf = (e: Entry): Point =>
    e.kind === 'card' ? { x: e.x + e.w, y: e.y + e.h / 2 } : { x: e.x, y: e.y }
  const endOf = (e: Entry): Point =>
    e.kind === 'card' ? { x: e.x, y: e.y + e.h / 2 } : { x: e.x, y: e.y }
  const bandOfRow = (r: number): [number, number] => [
    rowTop[r] as number,
    (rowTop[r] as number) + rowH(r),
  ]
  const segsByGutter = new Map<number, Seg[]>()
  const addSeg = (gutterIndex: number, a: number, b: number): Seg => {
    const seg = { gutter: gutterIndex, a: Math.min(a, b), b: Math.max(a, b), track: 0 }
    segsByGutter.set(gutterIndex, [...(segsByGutter.get(gutterIndex) ?? []), seg])
    return seg
  }
  const crowds = (source: Entry, from: number, to: number): boolean =>
    entries.some(
      (e) =>
        e.kind === 'card' &&
        e !== source &&
        e.x < source.x + source.w &&
        e.x + e.w > source.x &&
        e.y < to &&
        e.y + e.h > from,
    )
  const overBracket = (source: Entry, test: (b: Bracket) => boolean): boolean =>
    brackets.some((b) => {
      const xs = (byId.get(`S:${b.group}`) as Entry).x
      const xj = (byId.get(`J:${b.group}`) as Entry).x
      return xs < source.x + source.w && xj > source.x && test(b)
    })
  const freeAbove = (source: Entry): boolean => {
    const top = source.y - EXIT_CLEAR
    return (
      !crowds(source, top, source.y) &&
      !overBracket(
        source,
        (b) => (b.y1 > top && b.y1 < source.y) || (b.y1 < source.y && b.y1 + BRACKET_HEADER > top),
      )
    )
  }
  const freeBelow = (source: Entry): boolean => {
    const base = source.y + source.h
    return (
      !crowds(source, base, base + EXIT_CLEAR) &&
      !overBracket(source, (b) => b.y2 > base && b.y2 < base + EXIT_CLEAR)
    )
  }
  const leaving = new Map<string, Plan[]>()
  for (const plan of plans) {
    const from = byId.get(plan.link.from) as Entry
    const to = byId.get(plan.link.to) as Entry
    plan.ty = endOf(to).y
    plan.sy = from.kind === 'S' ? plan.ty : startOf(from).y
    if (from.kind === 'card') leaving.set(from.id, [...(leaving.get(from.id) ?? []), plan])
  }
  for (const [id, list] of leaving) {
    if (list.length < 2) continue
    const source = byId.get(id) as Entry
    const ordered = [...list].sort((p, q) => p.ty - q.ty)
    const side = [...ordered]
    if (specs.get(id)?.glyph === 'decision') {
      const movable = ordered.filter((plan) => !plan.straight)
      const first = movable[0]
      const last = movable[movable.length - 1]
      if (first && freeAbove(source)) {
        first.exit = 'top'
        first.sy = source.y - EXIT_RISE
        side.splice(side.indexOf(first), 1)
      }
      if (last && last !== first && freeBelow(source)) {
        last.exit = 'bottom'
        last.sy = source.y + source.h + EXIT_RISE
        side.splice(side.indexOf(last), 1)
      }
    }
    const sideStep = Math.min(SPREAD_STEP, (source.h - 8) / Math.max(1, side.length - 1))
    side.forEach((plan, i) => {
      plan.sy = source.y + source.h / 2 + (i - (side.length - 1) / 2) * sideStep
    })
  }
  for (const plan of plans) {
    plan.ry = plan.sy
    if (plan.straight) plan.ty = plan.sy
  }
  const byGutter = new Map<number, Plan[]>()
  for (const plan of plans) {
    if (plan.link.label && !plan.straight)
      byGutter.set(plan.ge, [...(byGutter.get(plan.ge) ?? []), plan])
  }
  const slotGap = labelSize('x')[1] + 4
  for (const list of byGutter.values()) {
    const ordered = [...list].sort((p, q) => p.sy - q.sy || p.ty - q.ty)
    let previous = Number.NEGATIVE_INFINITY
    for (const plan of ordered) {
      plan.ry = Math.max(plan.sy, previous + slotGap)
      previous = plan.ry
    }
    const overflow = (ordered[ordered.length - 1] as Plan).ry - (height - slotGap / 2)
    if (overflow > 0)
      for (const plan of ordered) plan.ry = Math.max(slotGap / 2, plan.ry - overflow)
    const jogged = ordered.filter((plan) => plan.ry !== plan.sy)
    jogged.forEach((plan, i) => {
      plan.stubX = zoneLeft(plan.ge) + 3 + i * STUB
    })
  }
  for (const plan of plans) {
    if (plan.straight) continue
    if (plan.mode === 'same') {
      if (plan.ry !== plan.ty) plan.segE = addSeg(plan.ge, plan.ry, plan.ty)
      continue
    }
    const [top, bottom] = bandOfRow(plan.row)
    const reach = (y: number) => (y <= top ? bottom : top)
    plan.segE = addSeg(plan.ge, plan.ry, reach(plan.ry))
    plan.segB = addSeg(plan.gb, plan.ty, reach(plan.ty))
  }
  const trackCount = Array.from<number>({ length: columns + 1 }).fill(0)
  for (const [g, list] of segsByGutter) {
    const result = assignTracks(list)
    list.forEach((seg, i) => {
      seg.track = result[i] as number
    })
    trackCount[g] = Math.max(0, ...result.map((t) => t + 1))
  }
  const trackX = (g: number, track: number): number => {
    const count = Math.max(1, trackCount[g] as number)
    return (
      (zoneLeft(g) + (stubW[g] as number) + (labelW[g] as number) + zoneRight(g)) / 2 +
      (track - (count - 1) / 2) * LANE_TRACK
    )
  }
  const rowSegs = new Map<number, { a: number; b: number; plan: Plan }[]>()
  for (const plan of plans) {
    if (plan.mode === 'same' || !plan.segE || !plan.segB) continue
    const xa = trackX(plan.ge, plan.segE.track)
    const xb = trackX(plan.gb, plan.segB.track)
    rowSegs.set(plan.row, [
      ...(rowSegs.get(plan.row) ?? []),
      { a: Math.min(xa, xb), b: Math.max(xa, xb), plan },
    ])
  }
  const rowY = new Map<Plan, number>()
  for (const [r, list] of rowSegs) {
    const result = assignTracks(list)
    list.forEach((item, i) => {
      rowY.set(item.plan, (rowTop[r] as number) + 8 + (result[i] as number) * ROW_TRACK)
    })
  }

  const placedEdges: PlacedEdge[] = plans.map((plan) => {
    const from = byId.get(plan.link.from) as Entry
    const to = byId.get(plan.link.to) as Entry
    const s = startOf(from)
    const e = endOf(to)
    let points: Point[]
    if (plan.straight) {
      points =
        from.kind === 'S'
          ? [s, { x: s.x, y: plan.sy }, e]
          : [{ x: s.x, y: plan.sy }, { x: e.x, y: plan.sy }, e]
    } else {
      const lead: Point[] = plan.exit
        ? [
            { x: from.x + from.w / 2, y: plan.exit === 'top' ? from.y : from.y + from.h },
            { x: from.x + from.w / 2, y: plan.sy },
            { x: s.x, y: plan.sy },
          ]
        : [{ x: s.x, y: plan.sy }]
      if (plan.ry !== plan.sy)
        lead.push({ x: plan.stubX, y: plan.sy }, { x: plan.stubX, y: plan.ry })
      if (plan.mode === 'same') {
        if (plan.segE) {
          const tx = trackX(plan.ge, plan.segE.track)
          points = [...lead, { x: tx, y: plan.ry }, { x: tx, y: e.y }, e]
        } else points = [...lead, e]
      } else {
        const xa = trackX(plan.ge, (plan.segE as Seg).track)
        const xb = trackX(plan.gb, (plan.segB as Seg).track)
        const rowLine = rowY.get(plan) as number
        points = [
          ...lead,
          { x: xa, y: plan.ry },
          { x: xa, y: rowLine },
          { x: xb, y: rowLine },
          { x: xb, y: e.y },
          e,
        ]
      }
    }
    points = dedupe(points)
    const labelAt: Point | null = plan.link.label
      ? {
          x: zoneLeft(plan.ge) + (stubW[plan.ge] as number) + (labelW[plan.ge] as number) / 2,
          y: plan.ry,
        }
      : null
    return {
      id: plan.link.id,
      from: plan.link.from,
      to: plan.link.to,
      label: plan.link.label,
      title: plan.link.title,
      points,
      labelAt,
    }
  })

  const outNodes: PlacedNode[] = [
    ...cards.map((card) => ({
      id: card.id,
      x: card.x,
      y: card.y,
      width: card.w,
      height: card.h,
      group: specs.get(card.id)?.shape === 'group',
      lane: card.lane >= 0 ? lanes[occ[card.lane] as number]?.id : undefined,
    })),
    ...entries
      .filter((e) => e.kind !== 'card')
      .map((e) => ({
        id: e.id,
        x: e.x - ANCHOR_SIZE / 2,
        y: e.y - ANCHOR_SIZE / 2,
        width: ANCHOR_SIZE,
        height: ANCHOR_SIZE,
        group: false,
        anchor: true,
      })),
  ]
  const outBrackets: PlacedBracket[] = brackets.map((b) => {
    const xs = (byId.get(`S:${b.group}`) as Entry).x
    const xj = (byId.get(`J:${b.group}`) as Entry).x
    const first = brackets.find((o) => o.group === b.group) === b
    return {
      group: b.group,
      x: xs,
      y: b.y1,
      width: Math.max(8, xj - xs),
      height: b.y2 - b.y1,
      head: first,
    }
  })
  const rails: PlacedRail[] = groups.flatMap((group) => {
    const mine = brackets.filter((b) => b.group === group)
    if (mine.length < 2) return []
    const y1 = Math.min(...mine.map((b) => b.y1))
    const y2 = Math.max(...mine.map((b) => b.y2))
    return [
      { group, x: (byId.get(`S:${group}`) as Entry).x, y1, y2 },
      { group, x: (byId.get(`J:${group}`) as Entry).x, y1, y2 },
    ]
  })
  const placedLanes: PlacedLane[] = occ.map((laneDef, l) => {
    const y =
      l === centralRow ? (rowTop[l] as number) + rowH(l) : l === 0 ? 0 : (rowTop[l] as number)
    const end = l === laneCount - 1 ? height : (rowTop[l + 1] as number)
    const def = lanes[laneDef] as FlowLane
    return { id: def.id, label: def.label, y, height: end - y }
  })
  return {
    nodes: outNodes,
    edges: placedEdges,
    width,
    height,
    vertical: false,
    lanes: placedLanes,
    brackets: outBrackets,
    rails,
  }
}
