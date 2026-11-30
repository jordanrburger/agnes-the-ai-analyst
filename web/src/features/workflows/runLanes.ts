import { useCallback, useState } from 'react'
import { readBootstrap } from '../../bootstrap'
import { supportsLaneRows, type FlowLane, type FlowNodeSpec } from '../../patterns/flowLayout'
import { agentColorFor } from '../../patterns/identityColors'
import { WORKFLOW_LANES, type DiagramModel } from './diagram'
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

export interface RunLanes {
  rows: boolean
  lanes: FlowLane[]
  nodes: FlowNodeSpec[]
}

const AGNES: FlowLane = {
  id: 'agnes',
  label: 'Agnes',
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
  anyShape?: boolean
}): RunLanes {
  const { mode, model, definition, steps = [], agentRuns, starter, viewer, design = false } = input
  const mine = new Set(
    [viewer?.name, viewer?.email]
      .filter((v): v is string => Boolean(v))
      .map((v) => v.toLowerCase()),
  )
  const person = (name: string, subtitle: string): FlowLane =>
    mine.has(name.toLowerCase())
      ? { id: 'person:you', label: 'You', color: 'violet', glyph: 'person' }
      : personLane(name, subtitle)
  if (mode === 'none' || (!input.anyShape && !supportsLaneRows(model.nodes))) {
    return { rows: false, lanes: [], nodes: model.nodes }
  }
  if (mode === 'kind') {
    const nodes = model.nodes.map((node) => ({ ...node, lane: node.lane ?? 'actions' }))
    return { rows: true, lanes: [...WORKFLOW_LANES], nodes: slotsFollow(nodes, model) }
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
      if (starter) return place(person(starter, 'Starter'))
      if (design && node.lane === 'people' && viewer)
        return place({ id: 'person:you', label: 'You', color: 'violet', glyph: 'person' })
      return place(AGNES)
    }
    if (node.shape === 'slot') return ''
    const key = meta?.stepKey
    const body = key ? findBody(definition, key) : null
    if (!key || !body) return place(AGNES)
    if (meta?.gate) {
      const who = describeApproval(body.approval)?.who
      return who ? place(person(who, 'Approver')) : place(AGNES)
    }
    const kind = stepKind(body)
    if (kind === 'agent') {
      const step = lastStep(key)
      const ref = step ? agentRuns?.[step.id] : undefined
      const name = ref?.agent_name ?? ref?.agent_slug ?? resolve(definition, body.agent)
      if (!name) return place(AGNES)
      const avatar = ref?.agent_slug ?? ref?.agent_id ?? name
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
      const who = lastStep(key)?.waits_for?.name || resolve(definition, body.human)
      return who ? place(person(who, 'Assignee')) : place(AGNES)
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
    return place(AGNES)
  }
  const nodes = model.nodes.map((node, index) => ({ ...node, lane: laneFor(node, index) }))
  return {
    rows: supportsLaneRows(model.nodes),
    lanes: [...lanes.values()],
    nodes: slotsFollow(nodes, model),
  }
}

function slotsFollow(nodes: FlowNodeSpec[], model: DiagramModel): FlowNodeSpec[] {
  const laneOf = new Map(nodes.map((node) => [node.id, node.lane]))
  return nodes.map((node) => {
    if (node.shape !== 'slot') return node
    const from = model.edges.find((edge) => edge.to === node.id)?.from
    const lane = from ? laneOf.get(from) : undefined
    return lane ? { ...node, lane } : node
  })
}
