import type { FlowEdgeSpec, FlowNodeSpec } from '../../patterns/flowLayout'

export type LoopDrawing = 'back' | 'unroll'

export const REPEAT_LABEL = 'repeat'

export interface LaneGraph {
  nodes: FlowNodeSpec[]
  edges: FlowEdgeSpec[]
  origins: (number | null)[]
}

interface Wire {
  edge: FlowEdgeSpec
  origin: number | null
  back: boolean
}

const withParent = (node: FlowNodeSpec, parent: string | undefined): FlowNodeSpec => {
  const out: FlowNodeSpec = { ...node }
  delete out.parent
  if (parent !== undefined) out.parent = parent
  return out
}

const asPill = (node: FlowNodeSpec): FlowNodeSpec => {
  const out: FlowNodeSpec = { ...node, shape: 'pill' }
  delete out.branches
  delete out.scope
  return out
}

export const withoutInsert = (edge: FlowEdgeSpec): FlowEdgeSpec => {
  const out: FlowEdgeSpec = { ...edge }
  delete out.insert
  return out
}

const keepInsert = (edge: FlowEdgeSpec, keep: boolean): FlowEdgeSpec =>
  keep || edge.insert === undefined ? edge : withoutInsert(edge)

export const repeats = (node: Pick<FlowNodeSpec, 'shape' | 'glyph' | 'scope'>): boolean =>
  node.shape === 'group' && node.glyph === 'repeat' && node.scope === undefined

export function descendants(nodes: readonly FlowNodeSpec[], id: string): Set<string> {
  const out = new Set<string>()
  const visit = (parent: string) => {
    for (const node of nodes) {
      if (node.parent !== parent || out.has(node.id)) continue
      out.add(node.id)
      visit(node.id)
    }
  }
  visit(id)
  return out
}

export function laneGraph(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  options: { loops?: LoopDrawing; keepForks?: boolean } = {},
): LaneGraph {
  const drawBack = (options.loops ?? 'back') === 'back'
  const original = new Map(nodes.map((node) => [node.id, node]))
  const flowing = edges.filter((edge) => !edge.reference)
  const kidsOf = (id: string, among: Iterable<FlowNodeSpec>) =>
    [...among].filter((node) => node.parent === id).map((node) => node.id)
  const ended = new Map<string, boolean>()
  const terminal = (id: string, seen: ReadonlySet<string> = new Set()): boolean => {
    const known = ended.get(id)
    if (known !== undefined) return known
    const node = original.get(id)
    if (!node || seen.has(id)) return false
    let result = node.shape === 'end'
    if (node.shape === 'group') {
      const kids = kidsOf(id, nodes)
      const inside = new Set(kids)
      const exits = kids.filter(
        (kid) => !flowing.some((edge) => edge.from === kid && inside.has(edge.to)),
      )
      const deeper = new Set(seen).add(id)
      result = exits.length > 0 && exits.every((kid) => terminal(kid, deeper))
    }
    ended.set(id, result)
    return result
  }
  const depth = (node: FlowNodeSpec): number => {
    let count = 0
    const seen = new Set<string>()
    for (let at = node.parent; at !== undefined && !seen.has(at); at = original.get(at)?.parent) {
      seen.add(at)
      count++
    }
    return count
  }
  const groups = nodes
    .map((node, order) => ({ node, order, depth: depth(node) }))
    .filter(({ node }) => node.shape === 'group')
    .sort((a, b) => a.depth - b.depth || a.order - b.order)
    .map(({ node }) => node)

  const specs = new Map(nodes.map((node) => [node.id, node]))
  let wires: Wire[] = edges.map((edge, index) => ({ edge, origin: index, back: false }))

  for (const group of groups) {
    const self = specs.get(group.id)
    if (!self) continue
    const frame = self.scope === 'branch' || self.branches === true
    if (self.branches === true && options.keepForks === true) continue
    const kids = kidsOf(group.id, specs.values())
    const inside = new Set(kids)
    const flow = wires.filter((wire) => !wire.back && !wire.edge.reference)
    const entries = kids.filter(
      (kid) => !flow.some((wire) => wire.edge.to === kid && inside.has(wire.edge.from)),
    )
    const exits = kids.filter(
      (kid) =>
        !terminal(kid) && !flow.some((wire) => wire.edge.from === kid && inside.has(wire.edge.to)),
    )
    for (const kid of kids) {
      const spec = specs.get(kid)
      if (spec) specs.set(kid, withParent(spec, self.parent))
    }
    const heads =
      entries.length > 0
        ? entries
        : wires.filter((wire) => wire.edge.from === group.id).map((wire) => wire.edge.to)
    const tails = exits.length > 0 ? exits : frame ? [] : [group.id]
    let lastInto = -1
    wires.forEach((wire, index) => {
      if (wire.edge.to === group.id) lastInto = index
    })
    const opening: Wire[] = frame
      ? []
      : entries.map((to) => ({ edge: { from: group.id, to }, origin: null, back: false }))
    const next: Wire[] = []
    wires.forEach((wire, index) => {
      if (wire.edge.to === group.id) {
        if (frame) {
          next.push(
            ...heads.map((to, at) => ({
              ...wire,
              edge: keepInsert({ ...wire.edge, to }, at === 0),
            })),
          )
        } else next.push(wire)
      } else if (wire.edge.from === group.id) {
        next.push(
          ...tails.map((from, at) => ({
            ...wire,
            edge: keepInsert({ ...wire.edge, from }, at === 0),
          })),
        )
      } else next.push(wire)
      if (index === lastInto) next.push(...opening)
    })
    if (lastInto < 0) next.push(...opening)
    if (!frame && drawBack && repeats(group) && kids.length > 0) {
      next.push(
        ...exits.map((from) => ({
          edge: { from, to: group.id, label: REPEAT_LABEL, reference: true },
          origin: null,
          back: true,
        })),
      )
    }
    wires = next
    if (frame) specs.delete(group.id)
    else specs.set(group.id, asPill(self))
  }

  const drawn = nodes.flatMap((node) => {
    const spec = specs.get(node.id)
    return spec ? [spec] : []
  })
  return {
    nodes: drawn,
    edges: wires.map((wire) => wire.edge),
    origins: wires.map((wire) => wire.origin),
  }
}
