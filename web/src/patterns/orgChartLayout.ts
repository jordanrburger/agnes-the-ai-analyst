import type { ReactNode } from 'react'

export type OrgChartKind = 'card' | 'accent'

export interface OrgChartGroup {
  title: string
  caption?: string
  detail?: string
}

export interface OrgChartDot {
  id: string
  label: string
  main: string
  mainDark: string
  slot?: number
}

export interface OrgChartNode {
  id: string
  kind?: OrgChartKind
  title: string
  badges?: ReactNode
  avatar?: ReactNode
  photoUrl?: string
  unit?: string
  subtitle?: string
  note?: string
  noteTone?: 'warning' | 'danger'
  muted?: boolean
  heat?: 1 | 2 | 3
  matchesBelow?: number
  dots?: readonly OrgChartDot[]
  dotsMore?: number
  dotsLabel?: string
  tooltip?: string
  href?: string
  onOpen?: () => void
  current?: boolean
  slim?: boolean
  reports?: number
  agents?: number
  countsLabel?: string
  details?: readonly string[]
  group?: OrgChartGroup
  childCount: number
  missing: number
  toggleLabel: string
  groupLabel: string
  loadingLabel: string
  moreLabel: string
}

export interface OrgChartTree {
  nodes: ReadonlyMap<string, OrgChartNode>
  children: ReadonlyMap<string, readonly string[]>
  roots: readonly string[]
}

type LayoutNode = Pick<OrgChartNode, 'childCount' | 'missing' | 'group' | 'slim'>

export interface LayoutTree {
  nodes: ReadonlyMap<string, LayoutNode>
  children: ReadonlyMap<string, readonly string[]>
  roots: readonly string[]
}

export type OrgChartDensity = 'detailed' | 'compact'

export interface ChartMetrics {
  cardW: number
  cardH: number
  plainH: number
  slimH: number
  moreH: number
  stubW: number
  stubH: number
  gapX: number
  gapY: number
  rowGap: number
  indent: number
}

export const METRICS: Record<OrgChartDensity, ChartMetrics> = {
  detailed: {
    cardW: 200,
    cardH: 68,
    plainH: 52,
    slimH: 32,
    moreH: 44,
    stubW: 88,
    stubH: 28,
    gapX: 16,
    gapY: 40,
    rowGap: 8,
    indent: 24,
  },
  compact: {
    cardW: 176,
    cardH: 52,
    plainH: 52,
    slimH: 32,
    moreH: 40,
    stubW: 88,
    stubH: 28,
    gapX: 14,
    gapY: 36,
    rowGap: 8,
    indent: 24,
  },
}
export const STACK_FROM = 4
export const TWO_COLUMNS_FROM = 7
export const FRAME_PAD = 14
export const FRAME_HEAD = 60
export const FRAME_HEAD_LINES = 2
export const FRAME_MIN_W = 264
export const MARGIN = 24
export const EXPAND_CARD_LIMIT = 150
export type ChartBoxKind = 'card' | 'more'

export interface ChartBox {
  id: string
  kind: ChartBoxKind
  parentId: string | null
  x: number
  y: number
  w: number
  h: number
}

export interface ChartFrame {
  id: string
  x: number
  y: number
  w: number
  h: number
  head: number
}

export interface ChartLink {
  from: string
  to: string
  x1: number
  y1: number
  x2: number
  y2: number
  bend: number
  spine?: number
}

export interface OrgChartLayout {
  width: number
  height: number
  boxes: ChartBox[]
  frames: ChartFrame[]
  links: ChartLink[]
  byId: ReadonlyMap<string, ChartBox>
}

export interface OrgChartInput {
  tree: LayoutTree
  isOpen: (id: string) => boolean
  hasMoreAtTop: boolean
  stubs?: ReadonlyMap<string, readonly string[]>
  density?: OrgChartDensity
  plain?: boolean
  detail?: 'far' | 'mid' | 'near'
  detailLines?: number
}

interface Port {
  id: string
  x: number
  y: number
}

interface Sub {
  w: number
  h: number
  anchor: number
  boxes: ChartBox[]
  frames: ChartFrame[]
  links: ChartLink[]
  leaf?: boolean
  ports?: Port[]
}

export const TOP_MORE_ID = 'more:top'

export function moreId(id: string): string {
  return `more:${id}`
}

export function stubId(id: string): string {
  return `stub:${id}`
}

export function stubCount(node: Pick<LayoutNode, 'childCount'>, kept: number): number {
  return Math.max(0, node.childCount - kept)
}

export function stubPlan(
  tree: LayoutTree,
  chains: readonly (readonly string[])[],
  expanded: ReadonlySet<string>,
): Map<string, readonly string[]> {
  const kept = new Map<string, Set<string>>()
  for (const chain of chains)
    chain.slice(0, -1).forEach((id, index) => {
      const next = chain[index + 1]
      if (next) kept.set(id, (kept.get(id) ?? new Set()).add(next))
    })
  const plan = new Map<string, readonly string[]>()
  for (const [id, set] of kept) {
    const node = tree.nodes.get(id)
    if (!node || set.size >= node.childCount || expanded.has(id)) continue
    const order = tree.children.get(id) ?? []
    const rank = (child: string) => {
      const at = order.indexOf(child)
      return at === -1 ? order.length : at
    }
    plan.set(
      id,
      [...set].sort((a, b) => rank(a) - rank(b)),
    )
  }
  return plan
}

export function leadsGroup(node: LayoutNode): boolean {
  return node.group !== undefined
}

function shift(sub: Sub, dx: number, dy: number): void {
  for (const box of sub.boxes) {
    box.x += dx
    box.y += dy
  }
  for (const frame of sub.frames) {
    frame.x += dx
    frame.y += dy
  }
  for (const link of sub.links) {
    link.x1 += dx
    link.x2 += dx
    link.y1 += dy
    link.y2 += dy
    link.bend += dy
    if (link.spine !== undefined) link.spine += dx
  }
  for (const port of sub.ports ?? []) {
    port.x += dx
    port.y += dy
  }
}

function leaf(box: Omit<ChartBox, 'x' | 'y'>): Sub {
  return {
    w: box.w,
    h: box.h,
    anchor: box.w / 2,
    boxes: [{ ...box, x: 0, y: 0 }],
    frames: [],
    links: [],
  }
}

function edge0(sub: Sub, gapX: number): number {
  const entry = sub.boxes[0]
  const frame = sub.frames.find((candidate) => candidate.id === entry?.id)
  const right = frame ? frame.x + frame.w : (entry?.x ?? 0) + (entry?.w ?? 0)
  return right + gapX
}

function stack(items: Sub[], cardCount: number, m: ChartMetrics): Sub {
  const cols = cardCount >= TWO_COLUMNS_FROM ? 2 : 1
  const rows = Math.ceil(items.length / cols)
  const width = m.cardW + m.indent + (cols === 2 ? m.cardW : 0)
  const spine = cols === 2 ? m.cardW + m.indent / 2 : m.indent / 2
  const heights = Array.from({ length: rows }, (_, row) =>
    Math.max(...items.filter((_, index) => index % rows === row).map((item) => item.h)),
  )
  const tops = heights.map((_, row) =>
    heights.slice(0, row).reduce((sum, height) => sum + height + m.rowGap, 0),
  )
  const boxes: ChartBox[] = []
  const ports: Port[] = []
  items.forEach((item, index) => {
    const col = Math.floor(index / rows)
    const row = index % rows
    const box = item.boxes[0] as ChartBox
    box.x = col === 0 ? (cols === 2 ? 0 : m.indent) : m.cardW + m.indent
    box.y = tops[row] ?? 0
    boxes.push(box)
    ports.push({
      id: box.id,
      x: cols === 2 && col === 0 ? box.x + box.w : box.x,
      y: box.y + box.h / 2,
    })
  })
  return {
    w: width,
    h: (tops[rows - 1] ?? 0) + (heights[rows - 1] ?? 0),
    anchor: spine,
    boxes,
    frames: [],
    links: [],
    ports,
  }
}

function place(
  id: string,
  parentId: string | null,
  input: OrgChartInput,
  m: ChartMetrics,
): Sub | null {
  const { tree, isOpen } = input
  const node = tree.nodes.get(id)
  if (!node) return null
  const bare = node.childCount === 0 && !leadsGroup(node)
  const cardH = node.slim && bare ? m.slimH : input.plain ? m.plainH : m.cardH
  const card = leaf({ id, kind: 'card', parentId, w: m.cardW, h: cardH })
  const open = node.childCount > 0 && isOpen(id)
  const kept = input.stubs?.get(id)
  const stubbed = open && kept !== undefined
  const shown = !open
    ? []
    : stubbed
      ? kept.filter((child) => tree.nodes.has(child))
      : (tree.children.get(id) ?? [])
  let children: Sub[] = []
  for (const child of shown) {
    const sub = place(child, id, input, m)
    if (sub) children.push(sub)
  }
  const more = (box: string, w: number, h: number): Sub => {
    const sub = leaf({ id: box, kind: 'more', parentId: id, w, h })
    sub.leaf = true
    return sub
  }
  if (stubbed) children.push(more(stubId(id), m.stubW, m.stubH))
  else if (open && node.missing > 0) children.push(more(moreId(id), m.cardW, m.moreH))
  if (!stubbed) {
    const slim = children.filter(
      (child) => child.leaf && tree.nodes.get(child.boxes[0]?.id ?? '')?.slim,
    )
    const leaves = children.filter((child) => child.leaf && !slim.includes(child))
    const cards = leaves.filter((child) => child.boxes[0]?.kind === 'card').length
    children =
      cards >= STACK_FROM
        ? [...children.filter((child) => !child.leaf), stack(leaves, cards, m)]
        : children.filter((child) => !slim.includes(child))
    if (slim.length > 0) children.push(stack(slim, 1, { ...m, rowGap: 4 }))
  }
  let sub: Sub = card
  if (bare) card.leaf = true
  if (children.length > 0) {
    const beside = stubbed && children.length === 2
    const offsets: number[] = []
    const anchors: number[] = []
    let at = 0
    children.forEach((child, index) => {
      const start = beside && index === 1 ? (children[0] ? edge0(children[0], m.gapX) : at) : at
      offsets.push(start)
      anchors.push(start + child.anchor)
      at = start + child.w + m.gapX
    })
    const row = Math.max(...children.map((child, index) => (offsets[index] ?? 0) + child.w))
    const centre = beside
      ? (anchors[0] ?? 0)
      : ((anchors[0] ?? 0) + (anchors[anchors.length - 1] ?? 0)) / 2
    const left = centre - m.cardW / 2
    const dx = Math.max(0, -left)
    const width = Math.max(row + dx, left + dx + m.cardW)
    const top = cardH + m.gapY
    const boxes = [...card.boxes.map((box) => ({ ...box, x: left + dx }))]
    const frames: ChartFrame[] = []
    const links: ChartLink[] = []
    children.forEach((child, index) => {
      shift(child, (offsets[index] ?? 0) + dx, top)
      boxes.push(...child.boxes)
      frames.push(...child.frames)
      links.push(...child.links)
      const x1 = centre + dx
      if (child.ports) {
        for (const port of child.ports)
          links.push({
            from: id,
            to: port.id,
            x1,
            y1: cardH,
            x2: port.x,
            y2: port.y,
            bend: cardH + m.gapY / 2,
            spine: (anchors[index] ?? 0) + dx,
          })
        return
      }
      links.push({
        from: id,
        to: child.boxes[0]?.id ?? '',
        x1,
        y1: cardH,
        x2: (anchors[index] ?? 0) + dx,
        y2: top,
        bend: cardH + (top - cardH) / 2,
      })
    })
    sub = {
      w: width,
      h: top + Math.max(...children.map((child) => child.h)),
      anchor: centre + dx,
      boxes,
      frames,
      links,
      leaf: false,
    }
  }
  if (!leadsGroup(node)) return sub
  const width = Math.max(sub.w + 2 * FRAME_PAD, FRAME_MIN_W)
  const inset = (width - sub.w) / 2
  shift(sub, inset, FRAME_HEAD)
  return {
    w: width,
    h: sub.h + FRAME_HEAD + FRAME_PAD,
    anchor: sub.anchor + inset,
    boxes: sub.boxes,
    frames: [
      { id, x: 0, y: 0, w: width, h: sub.h + FRAME_HEAD + FRAME_PAD, head: FRAME_HEAD },
      ...sub.frames,
    ],
    links: sub.links,
  }
}

export const DETAIL_LINE_H = 14
export const NEAR_EXTRA_W = 12

export function metricsFor(
  input: Pick<OrgChartInput, 'density' | 'detail' | 'detailLines'>,
): ChartMetrics {
  const base = METRICS[input.density ?? 'detailed']
  if (input.detail === 'far')
    return {
      ...base,
      cardW: 132,
      cardH: 44,
      plainH: 44,
      slimH: 28,
      moreH: 36,
      stubW: 96,
      stubH: 28,
      indent: 16,
      gapX: 8,
      gapY: 28,
      rowGap: 6,
    }
  if (input.detail === 'near') {
    const extra = DETAIL_LINE_H * (input.detailLines ?? 0)
    return {
      ...base,
      cardW: base.cardW + (extra > 0 ? NEAR_EXTRA_W : 0),
      cardH: base.cardH + extra,
      plainH: base.plainH + extra,
    }
  }
  return base
}

export function layoutOrgChart(input: OrgChartInput): OrgChartLayout {
  const m = metricsFor(input)
  const subs: Sub[] = []
  for (const id of input.tree.roots) {
    const sub = place(id, null, input, m)
    if (sub) subs.push(sub)
  }
  if (input.hasMoreAtTop)
    subs.push(leaf({ id: TOP_MORE_ID, kind: 'more', parentId: null, w: m.cardW, h: m.moreH }))
  const boxes: ChartBox[] = []
  const frames: ChartFrame[] = []
  const links: ChartLink[] = []
  let at = MARGIN
  let height = 0
  for (const sub of subs) {
    shift(sub, at, MARGIN)
    at += sub.w + m.gapX
    height = Math.max(height, sub.h)
    boxes.push(...sub.boxes)
    frames.push(...sub.frames)
    links.push(...sub.links)
  }
  return {
    width: subs.length === 0 ? 2 * MARGIN : at - m.gapX + MARGIN,
    height: height + 2 * MARGIN,
    boxes,
    frames,
    links,
    byId: new Map(boxes.map((box) => [box.id, box])),
  }
}

export type LayoutTrio = readonly [OrgChartLayout, OrgChartLayout, OrgChartLayout]

export function layoutTrio(input: Omit<OrgChartInput, 'detail'>): LayoutTrio {
  return [
    layoutOrgChart({ ...input, detail: 'far' }),
    layoutOrgChart({ ...input, detail: 'mid' }),
    layoutOrgChart({ ...input, detail: 'near' }),
  ]
}

function sameShape(trio: LayoutTrio): boolean {
  const [far, mid, near] = trio
  return [far, near].every(
    (other) =>
      other.boxes.length === mid.boxes.length &&
      other.links.length === mid.links.length &&
      other.frames.length === mid.frames.length &&
      other.boxes.every((box, index) => box.id === mid.boxes[index]?.id),
  )
}

export function mixLayouts(
  trio: LayoutTrio,
  weights: readonly [number, number, number],
): OrgChartLayout {
  const [far, mid, near] = trio
  if (!sameShape(trio)) return mid
  const [wf, wm, wn] = weights
  if (wm === 1) return mid
  const mix = (a: number, b: number, c: number) => a * wf + b * wm + c * wn
  const boxes = mid.boxes.map((box, index) => {
    const a = far.boxes[index] as ChartBox
    const c = near.boxes[index] as ChartBox
    return {
      ...box,
      x: mix(a.x, box.x, c.x),
      y: mix(a.y, box.y, c.y),
      w: mix(a.w, box.w, c.w),
      h: mix(a.h, box.h, c.h),
    }
  })
  return {
    width: mix(far.width, mid.width, near.width),
    height: mix(far.height, mid.height, near.height),
    boxes,
    frames: mid.frames.map((frame, index) => {
      const a = far.frames[index] as ChartFrame
      const c = near.frames[index] as ChartFrame
      return {
        ...frame,
        x: mix(a.x, frame.x, c.x),
        y: mix(a.y, frame.y, c.y),
        w: mix(a.w, frame.w, c.w),
        h: mix(a.h, frame.h, c.h),
        head: mix(a.head, frame.head, c.head),
      }
    }),
    links: mid.links.map((link, index) => {
      const a = far.links[index] as ChartLink
      const c = near.links[index] as ChartLink
      return {
        ...link,
        x1: mix(a.x1, link.x1, c.x1),
        y1: mix(a.y1, link.y1, c.y1),
        x2: mix(a.x2, link.x2, c.x2),
        y2: mix(a.y2, link.y2, c.y2),
        bend: mix(a.bend, link.bend, c.bend),
        ...(link.spine !== undefined && {
          spine: mix(a.spine ?? link.spine, link.spine, c.spine ?? link.spine),
        }),
      }
    }),
    byId: new Map(boxes.map((box) => [box.id, box])),
  }
}

export function collapseAllState(
  tree: LayoutTree,
  keep: ReadonlySet<string>,
): Record<string, boolean> {
  return Object.fromEntries(
    [...tree.nodes]
      .filter(([id, node]) => node.childCount > 0 && !keep.has(id))
      .map(([id]) => [id, false]),
  )
}

export interface ExpandAllState {
  open: Record<string, boolean>
  load: string[]
  shown: number
  stopped: boolean
}

export function expandAllState(tree: LayoutTree, limit = EXPAND_CARD_LIMIT): ExpandAllState {
  const open: Record<string, boolean> = {}
  const load: string[] = []
  let shown = tree.nodes.size
  let stopped = false
  const queue = [...tree.roots]
  for (let index = 0; index < queue.length; index += 1) {
    const id = queue[index] as string
    const node = tree.nodes.get(id)
    if (!node) continue
    const kids = tree.children.get(id) ?? []
    queue.push(...kids)
    if (node.childCount === 0) continue
    if (node.missing === 0) {
      open[id] = true
    } else if (!stopped && shown + node.missing <= limit) {
      open[id] = true
      load.push(id)
      shown += node.missing
    } else {
      stopped = true
      if (kids.length > 0) open[id] = true
    }
  }
  return { open, load, shown, stopped }
}

export function mergeOpen(
  prev: Readonly<Record<string, boolean>>,
  next: Readonly<Record<string, boolean>>,
): Readonly<Record<string, boolean>> {
  const changed = Object.keys(next).some((id) => prev[id] !== next[id])
  return changed ? { ...prev, ...next } : prev
}

export function pickAnchor(
  layout: OrgChartLayout,
  scroll: { left: number; top: number },
  view: { width: number; height: number },
  focusId?: string,
): string | undefined {
  if (focusId !== undefined && layout.byId.get(focusId)?.kind === 'card') return focusId
  const middleX = scroll.left + view.width / 2
  const middleY = scroll.top + view.height / 2
  let best: { id: string; distance: number } | undefined
  for (const box of layout.boxes) {
    if (box.kind !== 'card') continue
    const seen =
      box.x < scroll.left + view.width &&
      box.x + box.w > scroll.left &&
      box.y < scroll.top + view.height &&
      box.y + box.h > scroll.top
    if (!seen) continue
    const distance = Math.hypot(box.x + box.w / 2 - middleX, box.y + box.h / 2 - middleY)
    if (!best || distance < best.distance) best = { id: box.id, distance }
  }
  return best?.id
}

export interface ScrollTarget {
  x: number
  y: number
  w: number
  h: number
}

export interface ScrollPlan {
  target: ScrollTarget
  parent?: ScrollTarget
  pathMin: number
  pathMax: number
  reachMax?: number
  centre: boolean
}

export function pathExtent(layout: OrgChartLayout, ids: ReadonlySet<string>): [number, number] {
  const boxes = layout.boxes.filter((box) => ids.has(box.id))
  if (boxes.length === 0) return [0, 0]
  return [Math.min(...boxes.map((box) => box.x)), Math.max(...boxes.map((box) => box.x + box.w))]
}

export function initialScroll(
  plan: ScrollPlan,
  view: { width: number; height: number },
): { left: number; top: number } {
  const { target } = plan
  const middle = target.x + target.w / 2
  if (plan.centre) return { left: Math.max(0, middle - view.width / 2), top: 0 }
  const reach = Math.max(plan.pathMax, plan.reachMax ?? plan.pathMax)
  const span = reach - plan.pathMin
  const column = plan.pathMax - plan.pathMin
  const nearMin = plan.parent ? Math.min(plan.parent.x, target.x) : target.x
  const nearMax = plan.parent
    ? Math.max(plan.parent.x + plan.parent.w, target.x + target.w)
    : target.x + target.w
  let left = middle - view.width / 2
  if (span > 0 && span <= view.width) left = (plan.pathMin + reach) / 2 - view.width / 2
  else if (plan.reachMax !== undefined && column > 0 && column <= view.width - 2 * MARGIN)
    left = plan.pathMin - MARGIN
  else if (nearMax - nearMin <= view.width) left = (nearMin + nearMax) / 2 - view.width / 2
  if (target.x < left) left = target.x - MARGIN
  if (target.x + target.w > left + view.width) left = target.x + target.w + MARGIN - view.width
  const bottom = target.y + target.h + MARGIN
  return {
    left: Math.max(0, left),
    top: bottom > view.height ? bottom - view.height : 0,
  }
}

export function stubReach(layout: OrgChartLayout, ids: ReadonlySet<string>): number | undefined {
  const rights = [...ids].flatMap((id) => {
    const box = layout.byId.get(stubId(id))
    return box ? [box.x + box.w] : []
  })
  return rights.length > 0 ? Math.max(...rights) : undefined
}

export const LINK_RADIUS = 8

function corner(
  from: readonly [number, number],
  at: readonly [number, number],
  to: readonly [number, number],
): string {
  const before = Math.hypot(at[0] - from[0], at[1] - from[1])
  const after = Math.hypot(to[0] - at[0], to[1] - at[1])
  const r = Math.min(LINK_RADIUS, before / 2, after / 2)
  const straight = (at[0] - from[0]) * (to[1] - at[1]) === (at[1] - from[1]) * (to[0] - at[0])
  if (r < 1 || straight) return `L${at[0]} ${at[1]}`
  const ax = at[0] - ((at[0] - from[0]) / before) * r
  const ay = at[1] - ((at[1] - from[1]) / before) * r
  const bx = at[0] + ((to[0] - at[0]) / after) * r
  const by = at[1] + ((to[1] - at[1]) / after) * r
  return `L${ax} ${ay}Q${at[0]} ${at[1]} ${bx} ${by}`
}

export function linkPath(link: ChartLink): string {
  const points: (readonly [number, number])[] =
    link.spine === undefined
      ? [
          [link.x1, link.y1],
          [link.x1, link.bend],
          [link.x2, link.bend],
          [link.x2, link.y2],
        ]
      : [
          [link.x1, link.y1],
          [link.x1, link.bend],
          [link.spine, link.bend],
          [link.spine, link.y2],
          [link.x2, link.y2],
        ]
  for (let index = points.length - 1; index > 0; index -= 1) {
    const a = points[index] as readonly [number, number]
    const b = points[index - 1] as readonly [number, number]
    if (a[0] === b[0] && a[1] === b[1]) points.splice(index, 1)
  }
  const first = points[0] as readonly [number, number]
  const last = points[points.length - 1] as readonly [number, number]
  const bends = points
    .slice(1, -1)
    .map((at, index) =>
      corner(
        points[index] as readonly [number, number],
        at,
        points[index + 2] as readonly [number, number],
      ),
    )
  return `M${first[0]} ${first[1]}${bends.join('')}L${last[0]} ${last[1]}`
}

export type NavDirection = 'up' | 'down' | 'left' | 'right'

function slimLeaf(tree: LayoutTree, id: string): boolean {
  const node = tree.nodes.get(id)
  return Boolean(node?.slim) && node?.childCount === 0 && !node.group
}

function siblingOrder(layout: OrgChartLayout, tree: LayoutTree, parentId: string | null): string[] {
  if (parentId === null) return [...tree.roots, TOP_MORE_ID].filter((id) => layout.byId.has(id))
  const kids = tree.children.get(parentId) ?? []
  const stubbed = layout.byId.has(stubId(parentId))
  const ids = stubbed
    ? [...kids, stubId(parentId), moreId(parentId)]
    : [
        ...kids.filter((id) => !slimLeaf(tree, id)),
        moreId(parentId),
        ...kids.filter((id) => slimLeaf(tree, id)),
      ]
  return ids.filter((id) => layout.byId.has(id))
}

export function spatialTarget(
  layout: OrgChartLayout,
  tree: LayoutTree,
  from: string,
  direction: NavDirection,
): string | undefined {
  const box = layout.byId.get(from)
  if (!box) return undefined
  if (direction === 'up')
    return box.parentId && layout.byId.has(box.parentId) ? box.parentId : undefined
  if (direction === 'down') {
    if (box.kind !== 'card') return undefined
    const order = siblingOrder(layout, tree, from)
    return order.find((id) => layout.byId.get(id)?.kind === 'card') ?? order[0]
  }
  const order = siblingOrder(layout, tree, box.parentId)
  const at = order.indexOf(from)
  return order[at + (direction === 'left' ? -1 : 1)]
}
