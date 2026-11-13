import type { ReactNode } from 'react'

export type OrgChartKind = 'card' | 'accent'

export interface OrgChartGroup {
  title: string
  caption?: string
  detail?: string
}

export interface OrgChartNode {
  id: string
  kind?: OrgChartKind
  title: string
  badges?: ReactNode
  avatar?: ReactNode
  subtitle?: string
  note?: string
  noteTone?: 'warning' | 'danger'
  tooltip?: string
  href?: string
  onOpen?: () => void
  current?: boolean
  group?: OrgChartGroup
  childCount: number
  missing: number
  toggleLabel: string
  groupLabel: string
  loadingLabel: string
  moreLabel: string
  stubLabel?: string
}

export interface OrgChartTree {
  nodes: ReadonlyMap<string, OrgChartNode>
  children: ReadonlyMap<string, readonly string[]>
  roots: readonly string[]
}

type LayoutNode = Pick<OrgChartNode, 'childCount' | 'missing' | 'group'>

export interface LayoutTree {
  nodes: ReadonlyMap<string, LayoutNode>
  children: ReadonlyMap<string, readonly string[]>
  roots: readonly string[]
}

export const CARD_W = 208
export const CARD_H = 76
export const MORE_H = 56
export const GAP_X = 20
export const GAP_Y = 48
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
  stubs?: ReadonlyMap<string, string>
}

interface Sub {
  w: number
  h: number
  anchor: number
  boxes: ChartBox[]
  frames: ChartFrame[]
  links: ChartLink[]
}

export const TOP_MORE_ID = 'more:top'

export function moreId(id: string): string {
  return `more:${id}`
}

export function stubId(id: string): string {
  return `stub:${id}`
}

export function stubCount(node: Pick<LayoutNode, 'childCount'>): number {
  return Math.max(0, node.childCount - 1)
}

export function stubPlan(
  tree: LayoutTree,
  chain: readonly string[],
  expanded: ReadonlySet<string>,
): Map<string, string> {
  const plan = new Map<string, string>()
  chain.slice(0, -1).forEach((id, index) => {
    const node = tree.nodes.get(id)
    const next = chain[index + 1]
    if (node && next && node.childCount > 1 && !expanded.has(id)) plan.set(id, next)
  })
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

function edge0(sub: Sub): number {
  const entry = sub.boxes[0]
  const frame = sub.frames.find((candidate) => candidate.id === entry?.id)
  const right = frame ? frame.x + frame.w : (entry?.x ?? 0) + (entry?.w ?? 0)
  return right + GAP_X
}

function place(id: string, parentId: string | null, input: OrgChartInput): Sub | null {
  const { tree, isOpen } = input
  const node = tree.nodes.get(id)
  if (!node) return null
  const card = leaf({ id, kind: 'card', parentId, w: CARD_W, h: CARD_H })
  const open = node.childCount > 0 && isOpen(id)
  const kept = input.stubs?.get(id)
  const stubbed = open && kept !== undefined
  const shown = !open
    ? []
    : stubbed
      ? tree.nodes.has(kept)
        ? [kept]
        : []
      : (tree.children.get(id) ?? [])
  const children: Sub[] = []
  for (const child of shown) {
    const sub = place(child, id, input)
    if (sub) children.push(sub)
  }
  if (stubbed)
    children.push(leaf({ id: stubId(id), kind: 'more', parentId: id, w: CARD_W, h: MORE_H }))
  else if (open && node.missing > 0)
    children.push(leaf({ id: moreId(id), kind: 'more', parentId: id, w: CARD_W, h: MORE_H }))
  let sub: Sub = card
  if (children.length > 0) {
    const beside = stubbed && children.length === 2
    const offsets: number[] = []
    const anchors: number[] = []
    let at = 0
    children.forEach((child, index) => {
      const start = beside && index === 1 ? (children[0] ? edge0(children[0]) : at) : at
      offsets.push(start)
      anchors.push(start + child.anchor)
      at = start + child.w + GAP_X
    })
    const row = Math.max(...children.map((child, index) => (offsets[index] ?? 0) + child.w))
    const centre = beside
      ? (anchors[0] ?? 0)
      : ((anchors[0] ?? 0) + (anchors[anchors.length - 1] ?? 0)) / 2
    const left = centre - CARD_W / 2
    const dx = Math.max(0, -left)
    const width = Math.max(row + dx, left + dx + CARD_W)
    const top = CARD_H + GAP_Y
    const boxes = [...card.boxes.map((box) => ({ ...box, x: left + dx }))]
    const frames: ChartFrame[] = []
    const links: ChartLink[] = []
    children.forEach((child, index) => {
      shift(child, (offsets[index] ?? 0) + dx, top)
      boxes.push(...child.boxes)
      frames.push(...child.frames)
      links.push(...child.links)
      links.push({
        from: id,
        to: child.boxes[0]?.id ?? '',
        x1: centre + dx,
        y1: CARD_H,
        x2: (anchors[index] ?? 0) + dx,
        y2: top,
      })
    })
    sub = {
      w: width,
      h: top + Math.max(...children.map((child) => child.h)),
      anchor: centre + dx,
      boxes,
      frames,
      links,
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

export function layoutOrgChart(input: OrgChartInput): OrgChartLayout {
  const subs: Sub[] = []
  for (const id of input.tree.roots) {
    const sub = place(id, null, input)
    if (sub) subs.push(sub)
  }
  if (input.hasMoreAtTop)
    subs.push(leaf({ id: TOP_MORE_ID, kind: 'more', parentId: null, w: CARD_W, h: MORE_H }))
  const boxes: ChartBox[] = []
  const frames: ChartFrame[] = []
  const links: ChartLink[] = []
  let at = MARGIN
  let height = 0
  for (const sub of subs) {
    shift(sub, at, MARGIN)
    at += sub.w + GAP_X
    height = Math.max(height, sub.h)
    boxes.push(...sub.boxes)
    frames.push(...sub.frames)
    links.push(...sub.links)
  }
  return {
    width: subs.length === 0 ? 2 * MARGIN : at - GAP_X + MARGIN,
    height: height + 2 * MARGIN,
    boxes,
    frames,
    links,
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

export function anchoredScroll(
  before: ScrollTarget,
  after: ScrollTarget,
  scroll: { left: number; top: number },
): { left: number; top: number } {
  return {
    left: Math.max(0, after.x - (before.x - scroll.left)),
    top: Math.max(0, after.y - (before.y - scroll.top)),
  }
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
