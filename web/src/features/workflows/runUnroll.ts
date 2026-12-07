import type { FlowEdgeSpec, FlowNodeSpec } from '../../patterns/flowLayout'
import { pluralize } from '../../patterns/pluralize'
import type { DiagramInfo, DiagramModel } from './diagram'
import { descendants, repeats, withoutInsert } from './laneGraph'
import { decidedCase } from './runs'
import type { RunStep } from './types'

export type Round = readonly [key: string, index: number]

export interface RunDrawing {
  nodes: FlowNodeSpec[]
  edges: FlowEdgeSpec[]
  origins: (number | null)[]
  baseOf: ReadonlyMap<string, string>
  rounds: ReadonlyMap<string, readonly Round[]>
  stepsOf: ReadonlyMap<string, readonly RunStep[]>
  drawnOf: ReadonlyMap<string, string>
  model: DiagramModel
  steps: RunStep[]
}

interface Wire {
  edge: FlowEdgeSpec
  origin: number | null
}

const SEGMENT = /^(.*?)(?:~(\d+)|\[(\d+)\])$/

export function roundOf(branch: string, key: string): number | null {
  for (const segment of branch.split('/')) {
    const match = SEGMENT.exec(segment)
    if (match && match[1] === key) return Number(match[2] ?? match[3])
  }
  return null
}

const roundIn = (step: RunStep, key: string): number =>
  roundOf(step.branch ?? '', key) ?? step.iteration ?? 0

const fits = (step: RunStep, rounds: readonly Round[]): boolean =>
  rounds.every(([key, index]) => roundIn(step, key) === index)

const sameRounds = (a: readonly Round[], b: readonly Round[]): boolean =>
  a.length === b.length && startsWith(a, b)

const startsWith = (rounds: readonly Round[], prefix: readonly Round[]): boolean =>
  prefix.every(([key, index], at) => rounds[at]?.[0] === key && rounds[at]?.[1] === index)

const agree = (a: readonly Round[], b: readonly Round[]): boolean =>
  a.every(([key, index]) => b.every(([other, at]) => other !== key || at === index))

export const roundLabel = (index: number): string => `round ${index + 1}`

const copyOf = (id: string, index: number): string => `${id}~it${index + 1}`

function depthIn(nodes: readonly FlowNodeSpec[], node: FlowNodeSpec): number {
  const byId = new Map(nodes.map((each) => [each.id, each]))
  const seen = new Set<string>()
  let count = 0
  for (let at = node.parent; at !== undefined && !seen.has(at); at = byId.get(at)?.parent) {
    seen.add(at)
    count++
  }
  return count
}

export function takenFrame(
  info: DiagramInfo | undefined,
  steps: readonly RunStep[] | undefined,
): string | null | undefined {
  const chosen = decidedCase(steps?.[steps.length - 1])
  if (!info?.outcomes || chosen === undefined) return undefined
  const key = String(chosen)
  return key in info.outcomes ? info.outcomes[key] : undefined
}

export function unrollRun(input: {
  model: DiagramModel
  graph: {
    nodes: readonly FlowNodeSpec[]
    edges: readonly FlowEdgeSpec[]
    origins: readonly (number | null)[]
  }
  steps: readonly RunStep[]
}): RunDrawing {
  const { model, graph, steps } = input
  let nodes: FlowNodeSpec[] = [...graph.nodes]
  let wires: Wire[] = graph.edges.map((edge, index) => ({
    edge,
    origin: graph.origins[index] ?? null,
  }))
  const baseOf = new Map(nodes.map((node) => [node.id, node.id]))
  const rounds = new Map<string, readonly Round[]>(nodes.map((node) => [node.id, []]))
  const base = (id: string) => baseOf.get(id) ?? id
  const roundsOf = (id: string) => rounds.get(id) ?? []
  const taken = new Set(nodes.map((node) => node.id))
  const unique = (wanted: string): string => {
    let id = wanted
    for (let n = 2; taken.has(id); n++) id = `${wanted}~${n}`
    taken.add(id)
    return id
  }

  const loops = model.nodes
    .filter(repeats)
    .map((node, order) => ({ node, order, depth: depthIn(model.nodes, node) }))
    .sort((a, b) => a.depth - b.depth || a.order - b.order)
    .map(({ node }) => node)

  for (const loop of loops) {
    const key = model.info.get(loop.id)?.stepKey
    if (!key) continue
    const members = descendants(model.nodes, loop.id)
    const keys = new Set(
      [...members].flatMap((id) => {
        const stepKey = model.info.get(id)?.stepKey
        return stepKey ? [stepKey] : []
      }),
    )
    for (const pill of nodes.filter((node) => base(node.id) === loop.id)) {
      const scope = roundsOf(pill.id)
      const body = nodes.filter(
        (node) => members.has(base(node.id)) && sameRounds(roundsOf(node.id), scope),
      )
      if (body.length === 0) continue
      const seen = [
        ...new Set(
          steps
            .filter((step) => keys.has(step.step_path) && fits(step, scope))
            .map((step) => roundIn(step, key)),
        ),
      ].sort((a, b) => a - b)
      const first = seen[0]
      if (first === undefined) continue
      const bodyIds = new Set(body.map((node) => node.id))
      nodes = nodes.map((node) =>
        node.id === pill.id ? { ...node, detail: `Ran ${pluralize(seen.length, 'round')}` } : node,
      )
      wires = wires.map((wire) =>
        wire.edge.from === pill.id &&
        bodyIds.has(wire.edge.to) &&
        !wire.edge.reference &&
        !wire.edge.label
          ? { ...wire, edge: { ...wire.edge, label: roundLabel(first) } }
          : wire,
      )
      for (const node of body) rounds.set(node.id, [...scope, [key, first]])
      if (seen.length < 2) continue
      const ids = new Set(body.map((node) => node.id))
      const flow = wires.filter((wire) => !wire.edge.reference)
      const fed = flow
        .filter((wire) => wire.edge.from === pill.id && ids.has(wire.edge.to))
        .map((wire) => wire.edge.to)
      const entries =
        fed.length > 0
          ? [...new Set(fed)]
          : body
              .filter((node) => !flow.some((w) => w.edge.to === node.id && ids.has(w.edge.from)))
              .map((node) => node.id)
      const exits = body
        .filter(
          (node) =>
            node.shape !== 'end' &&
            !flow.some((wire) => wire.edge.from === node.id && ids.has(wire.edge.to)),
        )
        .map((node) => node.id)
      const named = new Map<string, string>()
      for (let at = 1; at < seen.length; at++) {
        for (const node of body)
          named.set(`${at}:${node.id}`, unique(copyOf(node.id, seen[at] as number)))
      }
      const name = (id: string, at: number) => (at === 0 ? id : (named.get(`${at}:${id}`) ?? id))
      const last = seen.length - 1
      const copies: FlowNodeSpec[] = []
      const added: Wire[] = []
      for (let at = 1; at < seen.length; at++) {
        const index = seen[at] as number
        for (const node of body) {
          const id = name(node.id, at)
          const copy: FlowNodeSpec = { ...node, id }
          if (node.parent !== undefined && ids.has(node.parent)) copy.parent = name(node.parent, at)
          if (node.unit !== undefined && ids.has(node.unit)) copy.unit = name(node.unit, at)
          copies.push(copy)
          baseOf.set(id, base(node.id))
          rounds.set(id, [...scope, [key, index]])
        }
        for (const from of exits) {
          for (const to of entries) {
            added.push({
              edge: { from: name(from, at - 1), to: name(to, at), label: roundLabel(index) },
              origin: null,
            })
          }
        }
        for (const wire of wires) {
          if (!ids.has(wire.edge.from) || !ids.has(wire.edge.to)) continue
          added.push({
            ...wire,
            edge: withoutInsert({
              ...wire.edge,
              from: name(wire.edge.from, at),
              to: name(wire.edge.to, at),
            }),
          })
        }
      }
      const after = Math.max(...body.map((node) => nodes.indexOf(node)))
      nodes = [...nodes.slice(0, after + 1), ...copies, ...nodes.slice(after + 1)]
      const next: Wire[] = []
      let placed = false
      for (const wire of wires) {
        if (ids.has(wire.edge.from) && !ids.has(wire.edge.to)) {
          if (!placed) next.push(...added)
          placed = true
          next.push({ ...wire, edge: { ...wire.edge, from: name(wire.edge.from, last) } })
        } else next.push(wire)
      }
      if (!placed) next.push(...added)
      wires = next
    }
  }

  const stepKeyOf = (id: string) => model.info.get(base(id))?.stepKey
  const drawnOf = new Map<string, string>()
  const byKey = new Map<string, FlowNodeSpec[]>()
  for (const node of nodes) {
    const key = stepKeyOf(node.id)
    if (key) byKey.set(key, [...(byKey.get(key) ?? []), node])
  }
  for (const step of steps) {
    const match = (byKey.get(step.step_path) ?? [])
      .filter((node) => fits(step, roundsOf(node.id)))
      .sort((a, b) => roundsOf(b.id).length - roundsOf(a.id).length)[0]
    if (match) drawnOf.set(step.id, match.id)
  }
  const stepsOf = new Map<string, RunStep[]>()
  for (const step of steps) {
    const id = drawnOf.get(step.id)
    if (id) stepsOf.set(id, [...(stepsOf.get(id) ?? []), step])
  }

  const frames = new Map<string, FlowNodeSpec[]>()
  for (const node of model.nodes) {
    if (node.scope === 'branch' && node.unit !== undefined)
      frames.set(node.unit, [...(frames.get(node.unit) ?? []), node])
  }
  const dropped = new Set<string>()
  for (const decision of nodes) {
    const options = frames.get(base(decision.id))
    if (!options || options.length < 2 || dropped.has(decision.id)) continue
    const scope = roundsOf(decision.id)
    const parts = options.map((frame) => {
      const inside = descendants(model.nodes, frame.id)
      return nodes.filter(
        (node) => inside.has(base(node.id)) && startsWith(roundsOf(node.id), scope),
      )
    })
    const taken = takenFrame(model.info.get(base(decision.id)), stepsOf.get(decision.id))
    const ran =
      taken === undefined
        ? parts.map((part) => part.some((node) => (stepsOf.get(node.id)?.length ?? 0) > 0))
        : options.map((frame) => frame.id === taken)
    if (taken === undefined && !ran.some(Boolean)) continue
    parts.forEach((part, at) => {
      if (!ran[at]) for (const node of part) dropped.add(node.id)
    })
  }
  if (dropped.size > 0) {
    nodes = nodes.filter((node) => !dropped.has(node.id))
    wires = wires.filter((wire) => !dropped.has(wire.edge.from) && !dropped.has(wire.edge.to))
  }

  const start = nodes[0]
  if (start) {
    const reachable = new Set<string>([start.id])
    const queue = [start.id]
    while (queue.length > 0) {
      const at = queue.pop() as string
      const next = [
        ...wires
          .filter((wire) => wire.edge.from === at && !wire.edge.reference)
          .map((wire) => wire.edge.to),
        ...nodes.filter((node) => node.parent === at).map((node) => node.id),
      ]
      for (const id of next)
        if (!reachable.has(id)) {
          reachable.add(id)
          queue.push(id)
        }
    }
    const orphans = new Set(
      nodes
        .filter(
          (node) =>
            !reachable.has(node.id) &&
            node.shape !== 'slot' &&
            node.shape !== 'end' &&
            (stepsOf.get(node.id)?.length ?? 0) === 0,
        )
        .map((node) => node.id),
    )
    if (orphans.size > 0) {
      nodes = nodes.filter((node) => !orphans.has(node.id))
      wires = wires.filter((wire) => !orphans.has(wire.edge.from) && !orphans.has(wire.edge.to))
    }
  }

  const present = new Set(nodes.map((node) => node.id))
  nodes = nodes.map((node) => {
    if (node.parent === undefined || (present.has(node.parent) && node.parent !== node.id))
      return node
    const orphan = { ...node }
    delete orphan.parent
    return orphan
  })
  const kept = wires.filter((wire) => present.has(wire.edge.from) && present.has(wire.edge.to))
  wires = kept

  const info = new Map<string, DiagramInfo>()
  for (const node of nodes) {
    const meta = model.info.get(base(node.id))
    if (meta) info.set(node.id, meta.stepKey ? { ...meta, stepKey: node.id } : meta)
  }
  const edges = wires.map((wire) => wire.edge)
  return {
    nodes,
    edges,
    origins: wires.map((wire) => wire.origin),
    baseOf,
    rounds,
    stepsOf,
    drawnOf,
    model: { nodes, edges, info, slots: [] },
    steps: steps.flatMap((step) => {
      const id = drawnOf.get(step.id)
      return id ? [{ ...step, step_path: id }] : []
    }),
  }
}

export function drawnEdges(
  drawing: Pick<RunDrawing, 'edges' | 'origins' | 'rounds' | 'drawnOf'>,
  edges: readonly number[],
  from: Pick<RunStep, 'id'> | null,
  to: Pick<RunStep, 'id'> | null,
): Set<number> {
  const wanted = new Set(edges)
  const roundsOf = (step: Pick<RunStep, 'id'> | null): readonly Round[] =>
    (step && drawing.rounds.get(drawing.drawnOf.get(step.id) ?? '')) || []
  const sender = roundsOf(from)
  const receiver = roundsOf(to)
  const out = new Set<number>()
  drawing.edges.forEach((edge, index) => {
    const origin = drawing.origins[index]
    if (origin === null || origin === undefined || !wanted.has(origin)) return
    if (!agree(drawing.rounds.get(edge.from) ?? [], sender)) return
    if (!agree(drawing.rounds.get(edge.to) ?? [], receiver)) return
    out.add(index)
  })
  return out
}
