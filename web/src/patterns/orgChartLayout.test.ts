import { describe, expect, it } from 'vitest'
import {
  CARD_H,
  CARD_W,
  FRAME_HEAD,
  FRAME_HEAD_LINES,
  GAP_X,
  GAP_Y,
  MARGIN,
  TOP_MORE_ID,
  collapseAllState,
  expandAllState,
  initialScroll,
  mergeOpen,
  pathExtent,
  pickAnchor,
  layoutOrgChart,
  linkPath,
  METRICS,
  moreId,
  spatialTarget,
  STACK_FROM,
  TWO_COLUMNS_FROM,
  stubCount,
  stubId,
  stubPlan,
  type ChartBox,
  type LayoutTree,
  type OrgChartGroup,
  type OrgChartLayout,
} from './orgChartLayout'

interface Spec {
  id: string
  parent: string | null
  children: number
  included: boolean
  group?: OrgChartGroup
}

function node(
  id: string,
  parent: string | null,
  children: number,
  included = true,
  extra: { group?: OrgChartGroup } = {},
): Spec {
  return { id, parent, children, included, ...extra }
}

function treeOf(specs: Spec[]): LayoutTree {
  const children = new Map<string, string[]>()
  const roots: string[] = []
  for (const spec of specs) {
    if (spec.parent === null) roots.push(spec.id)
    else children.set(spec.parent, [...(children.get(spec.parent) ?? []), spec.id])
  }
  return {
    nodes: new Map(
      specs.map((spec) => [
        spec.id,
        {
          childCount: spec.children,
          missing: spec.included ? 0 : spec.children - (children.get(spec.id)?.length ?? 0),
          group: spec.group,
        },
      ]),
    ),
    children,
    roots,
  }
}

function linesChain(tree: LayoutTree, id: string): string[] {
  const parent = new Map([...tree.children].flatMap(([from, list]) => list.map((c) => [c, from])))
  const chain = [id]
  for (let at = parent.get(id); at; at = parent.get(at)) chain.unshift(at)
  return chain
}

const overlap = (a: ChartBox, b: ChartBox) =>
  a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h

function expectNoOverlap(layout: OrgChartLayout) {
  for (let i = 0; i < layout.boxes.length; i += 1)
    for (let j = i + 1; j < layout.boxes.length; j += 1)
      expect(overlap(layout.boxes[i] as ChartBox, layout.boxes[j] as ChartBox)).toBe(false)
}

const open = () => true

describe('layoutOrgChart', () => {
  it('centres a parent over its children and drops each level one row down', () => {
    const tree = treeOf([
      node('person:a', null, 2),
      node('person:b', 'person:a', 0),
      node('person:c', 'person:a', 0),
    ])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    const a = layout.byId.get('person:a') as ChartBox
    const b = layout.byId.get('person:b') as ChartBox
    const c = layout.byId.get('person:c') as ChartBox
    expect(a.y).toBe(MARGIN)
    expect(b.y).toBe(MARGIN + CARD_H + GAP_Y)
    expect(c.x - b.x).toBe(CARD_W + GAP_X)
    expect(a.x + a.w / 2).toBe((b.x + b.w / 2 + c.x + c.w / 2) / 2)
    expect(layout.links).toHaveLength(2)
    expect(layout.links[0]).toMatchObject({ from: 'person:a', to: 'person:b' })
    expectNoOverlap(layout)
  })

  it('leaves the children of a collapsed node out and keeps its card', () => {
    const tree = treeOf([node('person:a', null, 1), node('person:b', 'person:a', 0)])
    const layout = layoutOrgChart({ tree, isOpen: () => false, hasMoreAtTop: false })
    expect(layout.boxes.map((box) => box.id)).toEqual(['person:a'])
    expect(layout.links).toEqual([])
    expect(layout.height).toBe(CARD_H + 2 * MARGIN)
  })

  it('adds a Show more box after the children of a branch it only holds in part', () => {
    const tree = treeOf([node('person:a', null, 5, false), node('person:b', 'person:a', 0)])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    const ids = layout.boxes.map((box) => box.id)
    expect(ids).toEqual(['person:a', 'person:b', moreId('person:a')])
    expect(layout.byId.get(moreId('person:a'))?.kind).toBe('more')
    expectNoOverlap(layout)
  })

  it('puts the roots side by side and ends them with the Show more at the top box', () => {
    const tree = treeOf([node('person:a', null, 0), node('person:z', null, 0)])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: true })
    expect(layout.boxes.map((box) => box.id)).toEqual(['person:a', 'person:z', TOP_MORE_ID])
    expect(layout.links).toEqual([])
    expect(layout.width).toBe(MARGIN * 2 + 3 * CARD_W + 2 * GAP_X)
  })

  it('frames an agent-led unit around its agent and the agents under it', () => {
    const lead = node('agent:lead', 'person:a', 2, true, { group: { title: 'Reporting' } })
    const tree = treeOf([
      node('person:a', null, 1),
      lead,
      node('agent:x', 'agent:lead', 0),
      node('agent:y', 'agent:lead', 0),
    ])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    expect(layout.frames).toHaveLength(1)
    const frame = layout.frames[0]
    const inside = ['agent:lead', 'agent:x', 'agent:y'].map((id) => layout.byId.get(id) as ChartBox)
    for (const box of inside) {
      expect(box.x).toBeGreaterThanOrEqual((frame?.x ?? 0) + 1)
      expect(box.x + box.w).toBeLessThanOrEqual((frame?.x ?? 0) + (frame?.w ?? 0))
      expect(box.y + box.h).toBeLessThanOrEqual((frame?.y ?? 0) + (frame?.h ?? 0))
    }
    expect(inside[0]?.y).toBe((frame?.y ?? 0) + FRAME_HEAD)
    expect(FRAME_HEAD).toBeGreaterThanOrEqual(FRAME_HEAD_LINES * 16 + 16)
    expect(frame?.head).toBe(FRAME_HEAD)
    const into = layout.links.find((link) => link.to === 'agent:lead')
    expect(into?.y2).toBe(frame?.y)
    expect(into?.x2).toBe((inside[0]?.x ?? 0) + CARD_W / 2)
    expectNoOverlap(layout)
  })

  it('lays a wide company out in one row without overlaps and nests the subtrees', () => {
    const managers = Array.from({ length: 40 }, (_, index) => `person:m${index}`)
    const nodes = [
      node('person:ceo', null, managers.length),
      ...managers.flatMap((id, index) => [
        node(id, 'person:ceo', 3),
        ...[0, 1, 2].map((kid) => node(`${id}:r${kid}`, id, index % 2 === 0 ? 1 : 0)),
        ...(index % 2 === 0
          ? [0, 1, 2].map((kid) => node(`${id}:r${kid}:s`, `${id}:r${kid}`, 0))
          : []),
      ]),
    ]
    const layout = layoutOrgChart({ tree: treeOf(nodes), isOpen: open, hasMoreAtTop: false })
    expect(layout.boxes).toHaveLength(nodes.length)
    expect(layout.width).toBeGreaterThan(40 * (3 * CARD_W))
    expectNoOverlap(layout)
    const ceo = layout.byId.get('person:ceo') as ChartBox
    expect(ceo.x + CARD_W / 2).toBeGreaterThan(layout.width / 2 - CARD_W)
    expect(ceo.x + CARD_W / 2).toBeLessThan(layout.width / 2 + CARD_W)
  })

  it('keeps a parent inside the chart when one child is much wider than the card', () => {
    const tree = treeOf([
      node('person:a', null, 1),
      node('person:b', 'person:a', 3),
      node('person:b1', 'person:b', 0),
      node('person:b2', 'person:b', 0),
      node('person:b3', 'person:b', 0),
    ])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    for (const box of layout.boxes) {
      expect(box.x).toBeGreaterThanOrEqual(MARGIN)
      expect(box.x + box.w).toBeLessThanOrEqual(layout.width - MARGIN)
    }
  })
})

describe('expand and collapse state', () => {
  const tree = treeOf([
    node('person:a', null, 2),
    node('person:b', 'person:a', 4, false),
    node('person:c', 'person:a', 0),
  ])

  it('collapses every branch except the kept line', () => {
    expect(collapseAllState(tree, new Set(['person:a']))).toEqual({ 'person:b': false })
  })

  it('opens every branch it holds and asks for the partial ones while they fit the limit', () => {
    expect(expandAllState(tree)).toEqual({
      open: { 'person:a': true, 'person:b': true },
      load: ['person:b'],
      shown: 7,
      stopped: false,
    })
  })

  it('stops at the limit, keeps what is loaded open and says it stopped', () => {
    expect(expandAllState(tree, 5)).toEqual({
      open: { 'person:a': true },
      load: [],
      shown: 3,
      stopped: true,
    })
  })

  it('takes the shallowest branches first', () => {
    const deep = treeOf([
      node('person:r', null, 2),
      node('person:x', 'person:r', 3, false),
      node('person:y', 'person:r', 1),
      node('person:z', 'person:y', 40, false),
    ])
    const plan = expandAllState(deep, 10)
    expect(plan.load).toEqual(['person:x'])
    expect(plan.stopped).toBe(true)
  })
})

describe('mergeOpen', () => {
  it('returns the same object when nothing changes, so a re-firing effect cannot loop', () => {
    const prev = { a: true, b: false }
    expect(mergeOpen(prev, { a: true })).toBe(prev)
    expect(mergeOpen(prev, {})).toBe(prev)
  })

  it('merges a real change', () => {
    expect(mergeOpen({ a: true }, { b: true })).toEqual({ a: true, b: true })
    expect(mergeOpen({ a: false }, { a: true })).toEqual({ a: true })
  })
})

describe('anchoring the view', () => {
  const tree = treeOf([
    node('person:a', null, 2),
    node('person:b', 'person:a', 0),
    node('person:c', 'person:a', 0),
  ])
  const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
  const view = { width: 400, height: 300 }

  it('picks the focused card, else the card nearest the middle of the view', () => {
    expect(pickAnchor(layout, { left: 0, top: 0 }, view, 'person:c')).toBe('person:c')
    const c = layout.byId.get('person:c') as ChartBox
    expect(pickAnchor(layout, { left: c.x - 100, top: 0 }, view)).toBe('person:c')
    expect(pickAnchor(layout, { left: 5000, top: 5000 }, view)).toBeUndefined()
  })
})

describe('card size', () => {
  it('is no taller than its content needs: a row, a line and a note', () => {
    expect(CARD_H).toBeLessThanOrEqual(88)
    expect(CARD_H).toBeGreaterThanOrEqual(64)
  })
})

describe('initialScroll', () => {
  const view = { width: 800, height: 500 }
  const box = (x: number, y: number) => ({ x, y, w: CARD_W, h: CARD_H })

  it('opens at the top with the viewer and the inked path in view', () => {
    const plan = { target: box(1500, 300), pathMin: 1100, pathMax: 1700, centre: false }
    const { left, top } = initialScroll(plan, view)
    expect(top).toBe(0)
    expect(left).toBeLessThanOrEqual(1100)
    expect(left + view.width).toBeGreaterThanOrEqual(1700)
  })

  it('keeps the viewer in view when the path is wider than the screen', () => {
    const plan = { target: box(3000, 100), pathMin: 0, pathMax: 4000, centre: false }
    const { left } = initialScroll(plan, view)
    expect(left).toBeLessThanOrEqual(3000)
    expect(left + view.width).toBeGreaterThanOrEqual(3000 + CARD_W)
  })

  it('centres the path column with the stubs beside it when they fit a 639px frame', () => {
    const narrow = { width: 639, height: 500 }
    const plan = { target: box(300, 200), pathMin: 300, pathMax: 300 + CARD_W, centre: false }
    const { left } = initialScroll({ ...plan, reachMax: 300 + 2 * CARD_W + GAP_X }, narrow)
    expect(left).toBeLessThanOrEqual(300)
    expect(left + narrow.width).toBeGreaterThanOrEqual(300 + 2 * CARD_W + GAP_X)
  })

  it('keeps the path column whole with a margin when the stubs do not fit', () => {
    const narrow = { width: 639, height: 500 }
    const plan = {
      target: box(300, 200),
      pathMin: 300,
      pathMax: 300 + CARD_W,
      reachMax: 300 + 4 * CARD_W,
      centre: false,
    }
    const { left } = initialScroll(plan, narrow)
    expect(left).toBe(300 - MARGIN)
    expect(left + narrow.width).toBeGreaterThanOrEqual(300 + CARD_W + MARGIN)
  })

  it('shows the viewer with their parent when the root is too far to fit', () => {
    const plan = {
      target: box(300, 300),
      parent: box(700, 100),
      pathMin: 300,
      pathMax: 5000,
      centre: false,
    }
    const { left } = initialScroll(plan, view)
    expect(left).toBeLessThanOrEqual(300)
    expect(left + view.width).toBeGreaterThanOrEqual(700 + CARD_W)
  })

  it('scrolls down only as far as the viewer needs when the line is deep', () => {
    const plan = { target: box(100, 900), pathMin: 100, pathMax: 292, centre: false }
    const { top } = initialScroll(plan, view)
    expect(top + view.height).toBeGreaterThanOrEqual(900 + CARD_H)
    expect(top).toBeLessThanOrEqual(900)
  })

  it('centres the start person from the top when a From is given', () => {
    const plan = { target: box(2000, 24), pathMin: 0, pathMax: 0, centre: true }
    const { left, top } = initialScroll(plan, view)
    expect(top).toBe(0)
    expect(left).toBe(2000 + CARD_W / 2 - 400)
  })

  it('never scrolls before the start', () => {
    const plan = { target: box(24, 24), pathMin: 24, pathMax: 216, centre: false }
    expect(initialScroll(plan, view)).toEqual({ left: 0, top: 0 })
  })

  it('reads the extent of the path from its boxes', () => {
    const tree = treeOf([node('person:a', null, 1), node('person:b', 'person:a', 0)])
    const layout = layoutOrgChart({ tree, isOpen: () => true, hasMoreAtTop: false })
    const [min, max] = pathExtent(layout, new Set(['person:a', 'person:b']))
    expect(max - min).toBe(CARD_W)
  })
})

describe('path view', () => {
  const level = Array.from({ length: 8 }, (_, index) => `person:c${index}`)
  const nodes = [
    node('person:root', null, 8),
    ...level.map((id) => node(id, 'person:root', 8)),
    ...Array.from({ length: 8 }, (_, index) => node(`person:v${index}`, 'person:c0', 0)),
  ]
  const tree = treeOf(nodes)
  const chain = linesChain(tree, 'person:v0')
  const reach = (layout: OrgChartLayout) => {
    const picked = chain.map((id) => layout.byId.get(id) as ChartBox)
    return Math.max(...picked.map((box) => box.x + box.w)) - Math.min(...picked.map((box) => box.x))
  }

  it('puts the root, the parent and the viewer within one frame once their peers are stubbed', () => {
    const wide = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    const stubs = stubPlan(tree, chain, new Set())
    const narrow = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false, stubs })
    expect(reach(wide)).toBeGreaterThan(1056)
    expect(reach(narrow)).toBeLessThanOrEqual(1056)
    expectNoOverlap(narrow)
  })

  describe('with a viewer who has reports', () => {
    const reports = Array.from({ length: 8 }, (_, index) =>
      node(`person:r${index}`, 'person:v0', 0),
    )
    const wide = treeOf([
      ...nodes.filter((entry) => entry.id !== 'person:v0'),
      node('person:v0', 'person:c0', 8),
      ...reports,
    ])
    const line = linesChain(wide, 'person:v0')

    it('keeps the root, the parent and the viewer in one column that fits a phone frame', () => {
      const stubs = stubPlan(wide, line, new Set())
      const layout = layoutOrgChart({ tree: wide, isOpen: open, hasMoreAtTop: false, stubs })
      const centres = line.map((id) => {
        const box = layout.byId.get(id) as ChartBox
        return box.x + box.w / 2
      })
      for (const centre of centres) expect(Math.abs(centre - (centres[0] ?? 0))).toBeLessThan(1)
      const picked = line.map((id) => layout.byId.get(id) as ChartBox)
      const span =
        Math.max(...picked.map((box) => box.x + box.w)) - Math.min(...picked.map((box) => box.x))
      expect(span).toBeLessThanOrEqual(639)
      for (const link of layout.links.filter((entry) => line.includes(entry.to)))
        expect(link.x1).toBe(link.x2)
      for (const report of reports) {
        const box = layout.byId.get(report.id) as ChartBox
        expect(box.y).toBeGreaterThan((layout.byId.get('person:v0') as ChartBox).y)
      }
      expectNoOverlap(layout)
    })

    it('keeps the same column from a start person down to the viewer', () => {
      const from = linesChain(wide, 'person:v0').slice(1)
      const stubs = stubPlan(wide, from, new Set())
      const layout = layoutOrgChart({ tree: wide, isOpen: open, hasMoreAtTop: false, stubs })
      const centres = from.map((id) => {
        const box = layout.byId.get(id) as ChartBox
        return box.x + box.w / 2
      })
      for (const centre of centres) expect(Math.abs(centre - (centres[0] ?? 0))).toBeLessThan(1)
      for (const box of layout.boxes) expect(box.x).toBeGreaterThanOrEqual(MARGIN)
      expectNoOverlap(layout)
    })
  })

  it('counts the peers each stub stands for', () => {
    const stubs = stubPlan(tree, chain, new Set())
    expect([...stubs]).toEqual([
      ['person:root', 'person:c0'],
      ['person:c0', 'person:v0'],
    ])
    expect(stubCount(tree.nodes.get('person:root') as { childCount: number })).toBe(7)
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false, stubs })
    expect(layout.byId.get(stubId('person:root'))?.kind).toBe('more')
    expect(layout.boxes.filter((box) => box.kind === 'more')).toHaveLength(2)
    expect(layout.boxes.filter((box) => box.kind === 'card')).toHaveLength(3)
  })

  it('restores the whole level when a stub is expanded', () => {
    const stubs = stubPlan(tree, chain, new Set(['person:root']))
    expect([...stubs.keys()]).toEqual(['person:c0'])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false, stubs })
    for (const id of level) expect(layout.byId.has(id)).toBe(true)
    expect(layout.byId.has(stubId('person:root'))).toBe(false)
  })

  it('stubs nothing on a line whose nodes have a single child', () => {
    const lone = treeOf([node('person:a', null, 1), node('person:b', 'person:a', 0)])
    expect(stubPlan(lone, ['person:a', 'person:b'], new Set()).size).toBe(0)
  })
})

function team(size: number, missing = false) {
  return treeOf([
    node('person:a', null, size, !missing),
    ...Array.from({ length: size }, (_, index) => node(`person:r${index}`, 'person:a', 0)),
  ])
}

describe('leaf reports around a spine', () => {
  it('keeps a small team in one row', () => {
    const layout = layoutOrgChart({ tree: team(STACK_FROM - 1), isOpen: open, hasMoreAtTop: false })
    expect(new Set(layout.boxes.filter((box) => box.parentId).map((box) => box.y)).size).toBe(1)
    expect(layout.links.every((link) => link.spine === undefined)).toBe(true)
  })

  it('stacks four to six leaves in one column with a spine left of the cards', () => {
    const layout = layoutOrgChart({ tree: team(STACK_FROM), isOpen: open, hasMoreAtTop: false })
    const reports = layout.boxes.filter((box) => box.parentId === 'person:a')
    expect(new Set(reports.map((box) => box.x)).size).toBe(1)
    expect(new Set(reports.map((box) => box.y)).size).toBe(STACK_FROM)
    const spine = layout.links[0]?.spine as number
    expect(spine).toBeLessThan(reports[0]?.x ?? 0)
    expect(layout.links.every((link) => link.spine === spine)).toBe(true)
    expect(layout.links.map((link) => link.y2)).toEqual(reports.map((box) => box.y + box.h / 2))
    const parent = layout.byId.get('person:a') as ChartBox
    expect(parent.x + parent.w / 2).toBe(spine)
    expectNoOverlap(layout)
  })

  it('splits seven or more into two columns on either side of the spine', () => {
    const layout = layoutOrgChart({
      tree: team(TWO_COLUMNS_FROM),
      isOpen: open,
      hasMoreAtTop: false,
    })
    const reports = layout.boxes.filter((box) => box.parentId === 'person:a')
    const columns = [...new Set(reports.map((box) => box.x))].sort((a, b) => a - b)
    expect(columns).toHaveLength(2)
    const spine = layout.links[0]?.spine as number
    expect((columns[0] ?? 0) + CARD_W).toBeLessThan(spine)
    expect(spine).toBeLessThan(columns[1] ?? 0)
    const left = layout.links.find((link) => link.to === reports[0]?.id)
    const right = layout.links.find((link) => link.to === reports[reports.length - 1]?.id)
    expect(left?.x2).toBe((columns[0] ?? 0) + CARD_W)
    expect(right?.x2).toBe(columns[1])
    expect(linkPath(left as NonNullable<typeof left>)).toContain(`H${spine}V`)
    expectNoOverlap(layout)
  })

  it('puts the Show more box in the stack and leaves a manager with a team in the row', () => {
    const tree = treeOf([
      node('person:a', null, 8, false),
      ...Array.from({ length: 4 }, (_, index) => node(`person:r${index}`, 'person:a', 0)),
      node('person:m', 'person:a', 2),
      node('person:m1', 'person:m', 0),
      node('person:m2', 'person:m', 0),
    ])
    const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: false })
    const more = layout.byId.get(moreId('person:a')) as ChartBox
    const first = layout.byId.get('person:r0') as ChartBox
    expect(more.x).toBe(first.x)
    expect(more.y).toBeGreaterThan(first.y)
    const manager = layout.byId.get('person:m') as ChartBox
    expect(manager.y).toBe(first.y)
    expect(manager.x).toBeLessThan(first.x)
    expectNoOverlap(layout)
  })

  it('is smaller and tighter when compact', () => {
    const wide = layoutOrgChart({ tree: team(3), isOpen: open, hasMoreAtTop: false })
    const compact = layoutOrgChart({
      tree: team(3),
      isOpen: open,
      hasMoreAtTop: false,
      density: 'compact',
    })
    expect(compact.byId.get('person:a')?.w).toBe(METRICS.compact.cardW)
    expect(compact.width).toBeLessThan(wide.width)
    expect(compact.height).toBeLessThan(wide.height)
  })
})

describe('spatial arrow keys', () => {
  const tree = treeOf([
    node('person:a', null, 3),
    node('person:b', 'person:a', 1),
    node('person:c', 'person:a', 0),
    node('person:d', 'person:a', 2, false),
    node('person:b1', 'person:b', 0),
  ])
  const layout = layoutOrgChart({ tree, isOpen: open, hasMoreAtTop: true })
  const go = (from: string, key: 'up' | 'down' | 'left' | 'right') =>
    spatialTarget(layout, tree, from, key)

  it('goes up to the manager and down to the first report', () => {
    expect(go('person:b', 'up')).toBe('person:a')
    expect(go('person:a', 'down')).toBe('person:b')
    expect(go('person:b1', 'up')).toBe('person:b')
    expect(go('person:a', 'up')).toBeUndefined()
    expect(go('person:c', 'down')).toBeUndefined()
  })

  it('goes down to the Show more box of a branch that holds no report yet', () => {
    expect(go('person:d', 'down')).toBe(moreId('person:d'))
    expect(go(moreId('person:d'), 'up')).toBe('person:d')
  })

  it('moves between siblings in tree order and stops at the ends', () => {
    expect(go('person:b', 'right')).toBe('person:c')
    expect(go('person:c', 'right')).toBe('person:d')
    expect(go('person:c', 'left')).toBe('person:b')
    expect(go('person:b', 'left')).toBeUndefined()
    expect(go('person:a', 'right')).toBe(TOP_MORE_ID)
  })
})
