import { useCallback, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { readBootstrap } from '../../bootstrap'
import type { FlowEdgeSpec, FlowLane, FlowNodeSpec } from '../../patterns/flowLayout'
import { agentColorFor } from '../../patterns/identityColors'
import { WORKFLOW_LANES, type DiagramModel } from './diagram'
import { laneGraph, type LoopDrawing } from './laneGraph'
import { findBody } from './passes'
import { describeApproval } from './plain'
import { clip, isObj, resolve, RUN_STARTER, stepKind, str } from './present'
import type { AgentRunRef, Definition, RunStep } from './types'

export type LaneMode = 'who' | 'kind' | 'none'

export const LANE_MODE_KEY = 'agnes.workflowRunLanes'
export const DEFAULT_LANE_MODE: LaneMode = 'who'

export function parseLaneMode(raw: string | null): LaneMode {
  return raw === 'kind' || raw === 'none' || raw === 'who' ? raw : DEFAULT_LANE_MODE
}

function readLaneMode(): LaneMode {
  try {
    return parseLaneMode(window.localStorage.getItem(LANE_MODE_KEY))
  } catch {
    return DEFAULT_LANE_MODE
  }
}

export function viewerOf(): { name: string | null; email: string | null } | undefined {
  try {
    const user = readBootstrap().user
    return { name: user.name, email: user.email }
  } catch {
    return undefined
  }
}

export function useLaneMode(): [LaneMode, (mode: LaneMode) => void] {
  const [mode, setMode] = useState<LaneMode>(readLaneMode)
  const pick = useCallback((next: LaneMode) => {
    setMode(next)
    try {
      window.localStorage.setItem(LANE_MODE_KEY, next)
    } catch {
      return
    }
  }, [])
  return [mode, pick]
}

export const AGENT_NAMES_KEY = ['workflows', 'editor', 'agent-names'] as const

export async function agentNames(api: ApiClient): Promise<Map<string, string>> {
  const body: unknown = await unwrap(
    api.GET('/api/v1/agents', { params: { query: { runnable: true, view: 'picker' } } }),
  )
  const rows = (isObj(body) && Array.isArray(body.data) ? body.data : []).filter(isObj)
  return new Map(
    rows.flatMap((row) => {
      const slug = str(row.slug)
      const name = str(row.name)
      return slug && name ? [[slug, name] as const] : []
    }),
  )
}

export interface RunLanes {
  rows: boolean
  lanes: FlowLane[]
  nodes: FlowNodeSpec[]
  edges: FlowEdgeSpec[]
  origins: (number | null)[]
}

const BUILT_IN: FlowLane = {
  id: 'built-in',
  label: 'Built in',
  subtitle: 'Data, checks, artifacts',
  color: 'teal',
  glyph: 'action',
}
const NAME_MAX = 32

function personLane(name: string, subtitle: string): FlowLane {
  return {
    id: `person:${name.toLowerCase()}`,
    label: clip(name, NAME_MAX),
    subtitle,
    color: 'violet',
    glyph: 'person',
  }
}

export function runLanes(input: {
  mode: LaneMode
  model: DiagramModel
  definition: Definition
  steps?: readonly RunStep[]
  agentRuns?: Readonly<Record<string, AgentRunRef>>
  starter?: string | null
  viewer?: { name?: string | null; email?: string | null }
  design?: boolean
  loops?: LoopDrawing
  agentNames?: ReadonlyMap<string, string>
}): RunLanes {
  const { mode, model, definition, steps = [], agentRuns, starter, viewer } = input
  const mine = new Set(
    [viewer?.name, viewer?.email]
      .filter((v): v is string => Boolean(v))
      .map((v) => v.toLowerCase()),
  )
  const person = (name: string, subtitle: string): FlowLane =>
    mine.has(name.toLowerCase())
      ? { id: 'person:you', label: 'You', color: 'violet', glyph: 'person' }
      : personLane(name, subtitle)
  if (mode === 'none') {
    const byWho = runLanes({ ...input, mode: 'who' })
    const rank = new Map(byWho.lanes.map((lane, index) => [lane.id, index]))
    const order = new Map(byWho.nodes.map((node) => [node.id, rank.get(node.lane ?? '') ?? 0]))
    if (input.loops !== undefined) {
      const flat = laneGraph(model.nodes, model.edges, {
        loops: input.loops,
        keepForks: true,
      })
      return { rows: false, lanes: [], ...flat, nodes: inLaneOrder(flat.nodes, order) }
    }
    return {
      rows: false,
      lanes: [],
      nodes: inLaneOrder(model.nodes, order),
      edges: model.edges,
      origins: model.edges.map((_, index) => index),
    }
  }
  const flat = laneGraph(model.nodes, model.edges, { loops: input.loops })
  const grouped = new Set(model.nodes.filter((node) => node.shape === 'group').map((n) => n.id))
  const follows = (node: FlowNodeSpec) =>
    node.shape === 'slot' || node.shape === 'end' || grouped.has(node.id) || joinsDecision(node)
  if (mode === 'kind') {
    const nodes = flat.nodes.map((node) =>
      follows(node) ? node : { ...node, lane: node.lane ?? 'actions' },
    )
    return {
      rows: true,
      lanes: [...WORKFLOW_LANES],
      nodes: following(nodes, flat.edges, follows, () => 'actions', flat.nodes[0]?.id),
      edges: flat.edges,
      origins: flat.origins,
    }
  }
  const lanes = new Map<string, FlowLane>()
  const place = (lane: FlowLane): string => {
    if (!lanes.has(lane.id)) lanes.set(lane.id, lane)
    return lane.id
  }
  const lastStep = (key: string): RunStep | undefined =>
    [...steps].reverse().find((step) => step.step_path === key)
  const laneFor = (node: FlowNodeSpec, index: number): string => {
    const meta = model.info.get(node.id)
    if (index === 0 && !meta?.stepKey) {
      if (node.lane === 'people') {
        if (starter) return place(person(starter, 'Starter'))
        if (viewer)
          return place({ id: 'person:you', label: 'You', color: 'violet', glyph: 'person' })
      }
      return place(BUILT_IN)
    }
    if (follows(node)) return ''
    const key = meta?.stepKey
    const body = key ? findBody(definition, key) : null
    if (!key || !body) return place(BUILT_IN)
    if (meta?.gate) {
      const who = describeApproval(body.approval)?.who
      return who ? place(person(who, 'Approver')) : place(BUILT_IN)
    }
    const kind = stepKind(body)
    if (kind === 'agent') {
      const step = lastStep(key)
      const ref = step ? agentRuns?.[step.id] : undefined
      const slug = resolve(definition, body.agent)
      const name =
        (slug ? input.agentNames?.get(slug) : undefined) ??
        ref?.agent_name ??
        (ref?.agent_slug ? (input.agentNames?.get(ref.agent_slug) ?? ref.agent_slug) : undefined) ??
        (slug || '')
      if (!name) return place(BUILT_IN)
      const avatar = ref?.agent_slug ?? ref?.agent_id ?? (slug || name)
      return place({
        id: `agent:${name.toLowerCase()}`,
        label: clip(name, NAME_MAX),
        subtitle: 'Agent',
        color: agentColorFor(avatar).name,
        glyph: 'agent',
        avatar,
      })
    }
    if (kind === 'human') {
      if (str(body.human) === RUN_STARTER) {
        return place(person(starter ?? 'Whoever started the run', 'Assignee'))
      }
      const who = resolve(definition, body.human) || lastStep(key)?.waits_for?.name
      return who ? place(person(who, 'Assignee')) : place(BUILT_IN)
    }
    if (kind === 'call') {
      const call = str(body.call) || str(body.action)
      if (call === 'tool.read' || call === 'tool.write') {
        const arguments_ = isObj(body.input) ? body.input : {}
        const connection = resolve(definition, arguments_.connection)
        if (connection) {
          return place({
            id: `connection:${connection.toLowerCase()}`,
            label: clip(connection, NAME_MAX),
            subtitle: 'Connection',
            color: 'slate',
            glyph: 'plug',
          })
        }
      }
    }
    return place(BUILT_IN)
  }
  const nodes = flat.nodes.map((node, index) => ({ ...node, lane: laneFor(node, index) }))
  const placed = following(nodes, flat.edges, follows, () => place(BUILT_IN), flat.nodes[0]?.id)
  return {
    rows: true,
    lanes: [...lanes.values()],
    nodes: placed,
    edges: flat.edges,
    origins: flat.origins,
  }
}

export function inLaneOrder<T extends readonly FlowNodeSpec[]>(
  nodes: T,
  order: ReadonlyMap<string, number>,
): T | FlowNodeSpec[] {
  const slots = new Map<string, number[]>()
  nodes.forEach((node, index) => {
    if (node.parent !== undefined)
      slots.set(node.parent, [...(slots.get(node.parent) ?? []), index])
  })
  const out = [...nodes]
  for (const indexes of slots.values()) {
    const sorted = indexes
      .map((index) => nodes[index] as FlowNodeSpec)
      .sort((a, b) => (order.get(a.id) ?? 0) - (order.get(b.id) ?? 0))
    indexes.forEach((index, at) => {
      out[index] = sorted[at] as FlowNodeSpec
    })
  }
  return out.every((node, index) => node === nodes[index]) ? nodes : out
}

const joinsDecision = (node: FlowNodeSpec): boolean =>
  node.shape === 'pill' && node.unit !== undefined && node.unit !== node.id

function following(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  follows: (node: FlowNodeSpec) => boolean,
  fallback: () => string,
  start?: string,
): FlowNodeSpec[] {
  const byId = new Map(nodes.map((node) => [node.id, node]))
  const before = new Map<string, string>()
  const opens = new Map<string, string>()
  for (const edge of edges) {
    if (edge.reference) continue
    if (!before.has(edge.to)) before.set(edge.to, edge.from)
    if (!opens.has(edge.from)) opens.set(edge.from, edge.to)
  }
  const real = (id: string | undefined, next: ReadonlyMap<string, string>): string | undefined => {
    const seen = new Set<string>()
    let at = id
    while (at !== undefined && byId.get(at)?.shape === 'slot' && !seen.has(at)) {
      seen.add(at)
      const step = next.get(at)
      if (step === undefined) break
      at = step
    }
    return at
  }
  const anchorOf = (node: FlowNodeSpec): string | undefined => {
    if (joinsDecision(node)) return node.unit
    const prior = real(before.get(node.id), before)
    if (prior !== start || node.shape !== 'pill') return prior
    return real(opens.get(node.id), opens) ?? prior
  }
  const found = new Map<string, string>()
  const laneOf = (id: string, seen: ReadonlySet<string>): string | undefined => {
    const node = byId.get(id)
    if (!node) return undefined
    if (!follows(node)) return node.lane || undefined
    const known = found.get(id)
    if (known !== undefined) return known
    if (seen.has(id)) return undefined
    const anchor = anchorOf(node)
    const lane = anchor ? laneOf(anchor, new Set(seen).add(id)) : undefined
    if (lane) found.set(id, lane)
    return lane
  }
  return nodes.map((node) =>
    follows(node) ? { ...node, lane: laneOf(node.id, new Set()) ?? fallback() } : node,
  )
}
