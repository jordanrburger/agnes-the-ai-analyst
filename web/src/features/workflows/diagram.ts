import { FINISHED_WORD, type StatusTone } from '../../patterns/statusWords'
import type { FlowEdgeSpec, FlowLane, FlowNodeSpec, FlowStatus } from '../../patterns/flowLayout'
import {
  clip,
  humanize,
  isObj,
  items,
  list,
  resolve,
  stepKind,
  str,
  triggerText,
  type Obj,
} from './present'
import { describeCondition } from './conditions'
import { describeApproval, describeReferences, loopScope } from './plain'
import { stepMark, stepState } from './runs'
import type { Definition, RunStep } from './types'

export interface DiagramInfo {
  path: string
  stepKey?: string
  gate?: boolean
  gated?: boolean
}

export interface DiagramModel {
  nodes: FlowNodeSpec[]
  edges: FlowEdgeSpec[]
  info: Map<string, DiagramInfo>
}

interface Link {
  id: string
  label?: string
  title?: string
}

export const WORKFLOW_LANES: readonly FlowLane[] = [
  { id: 'people', label: 'People' },
  { id: 'agents', label: 'Agents' },
  { id: 'checks', label: 'Checks' },
  { id: 'actions', label: 'Actions' },
]

export function approvalLane(value: unknown): 'people' | 'checks' {
  const parts = (Array.isArray(value) ? value : value === undefined ? [] : [value])
    .filter((part): part is string => typeof part === 'string')
    .flatMap((part) => part.split(/\s+or\s+/i))
    .map((part) => part.trim())
    .filter((part) => part && part !== 'none')
  return parts.length > 0 && parts.every((part) => !/^agent\b/i.test(part)) ? 'people' : 'checks'
}

const TITLE_MAX = 56
const DETAIL_MAX = 88
const WHEN_MAX = 64

function serviceOf(call: string): string {
  const head = call.split('.')[0] ?? ''
  return head ? humanize(head) : ''
}

const CALL_LABELS: Record<string, string> = {
  'agnes.query': 'Data query',
  'tool.read': 'Connected tool read',
  'tool.write': 'Connected tool',
  'agnes.recipients': 'People to contact',
  'agnes.search_collection': 'Collection search',
  'web.fetch': 'Web page read',
}

export function stepAnchor(path: string): string {
  let out = 'workflow-step-'
  for (const byte of new TextEncoder().encode(path)) {
    const char = String.fromCharCode(byte)
    out += /[A-Za-z0-9-]/.test(char) ? char : `_${byte.toString(16).toUpperCase().padStart(2, '0')}`
  }
  return out
}

export function diagramModel(definition: Definition): DiagramModel {
  const nodes: FlowNodeSpec[] = []
  const edges: FlowEdgeSpec[] = []
  const info = new Map<string, DiagramInfo>()
  const taken = new Set<string>()
  let loops: ReadonlySet<string> = new Set()

  const unique = (base: string): string => {
    let id = `n:${base}`
    for (let n = 2; taken.has(id); n++) id = `n:${base}~${n}`
    taken.add(id)
    return id
  }
  const add = (spec: Omit<FlowNodeSpec, 'id'>, base: string, meta: DiagramInfo): string => {
    const id = unique(base)
    nodes.push({ ...spec, id, title: clip(spec.title, TITLE_MAX) })
    info.set(id, meta)
    return id
  }
  const join = (from: readonly Link[], to: string) => {
    for (const link of from) edges.push({ from: link.id, to, label: link.label, title: link.title })
  }

  const walk = (
    entries: [string, Obj][],
    prevs: Link[],
    parent: string | undefined,
    parentPath: string,
  ): Link[] => {
    let current = prevs
    for (const [name, body] of entries) {
      const kind = stepKind(body)
      const title = humanize(name)
      const path = parentPath ? `${parentPath} › ${title}` : title
      if (kind === 'group') {
        current = walk(items(body.do), current, parent, path)
        continue
      }
      if (kind === 'switch') {
        const decision = add(
          {
            shape: 'pill',
            tone: 'flow',
            glyph: 'decision',
            title: `${title}?`,
            lane: 'checks',
            parent,
            openable: true,
          },
          name,
          { path, stepKey: name },
        )
        join(current, decision)
        const exits: Link[] = []
        let endsHere = false
        const cases = list(body.switch)
        for (const [index, entry] of cases.entries()) {
          if (!isObj(entry)) continue
          if (Array.isArray(entry.do)) {
            const said =
              typeof entry.when === 'string'
                ? describeCondition(entry.when, loops)
                : typeof entry.when === 'boolean'
                  ? { text: entry.when ? 'Always' : 'Never', exact: String(entry.when) }
                  : { text: `Option ${index + 1}`, exact: '' }
            exits.push(
              ...walk(
                items(entry.do),
                [{ id: decision, label: clip(said.text, WHEN_MAX), title: said.exact }],
                parent,
                path,
              ),
            )
          }
          if ('default' in entry) {
            if (Array.isArray(entry.default))
              exits.push(
                ...walk(items(entry.default), [{ id: decision, label: 'otherwise' }], parent, path),
              )
            else endsHere = true
          }
        }
        const hasDefault = cases.some((entry) => isObj(entry) && 'default' in entry)
        if (endsHere || !hasDefault) {
          const end = add(
            { shape: 'end', tone: 'flow', glyph: 'end', title: 'End', parent },
            `${name}~end`,
            { path },
          )
          edges.push({ from: decision, to: end, label: 'otherwise' })
        }
        current = exits
        continue
      }
      if (kind === 'fork') {
        const group = add(
          {
            shape: 'group',
            tone: 'flow',
            glyph: 'fork',
            title,
            detail: 'at the same time',
            parent,
            branches: true,
          },
          name,
          { path, stepKey: name },
        )
        join(current, group)
        for (const [branch, branchBody] of Object.entries(isObj(body.fork) ? body.fork : {})) {
          if (isObj(branchBody)) walk([[branch, branchBody]], [], group, path)
        }
        current = [{ id: group }]
        continue
      }
      if (kind === 'loop') {
        const loop = isObj(body.for) ? body.for : {}
        const max = typeof loop.max_iterations === 'number' ? loop.max_iterations : '?'
        const group = add(
          {
            shape: 'group',
            tone: 'flow',
            glyph: 'repeat',
            title,
            detail: `repeat up to ${max} times`,
            parent,
          },
          name,
          { path, stepKey: name },
        )
        join(current, group)
        const outer = loops
        loops = loopScope(outer, loop)
        walk(items(loop.do), [], group, path)
        loops = outer
        current = [{ id: group, label: 'when done' }]
        continue
      }
      if (kind === 'rework') {
        const block = isObj(body.rework) ? body.rework : {}
        const max = typeof block.max_repeats === 'number' ? block.max_repeats : '?'
        const group = add(
          {
            shape: 'group',
            tone: 'flow',
            glyph: 'repeat',
            title,
            detail: `Repeats up to ${max} times when rejected`,
            parent,
          },
          name,
          { path, stepKey: name },
        )
        join(current, group)
        walk(items(block.do), [], group, path)
        current = [{ id: group, label: 'when done' }]
        continue
      }
      const meta: DiagramInfo = { path, stepKey: name }
      let id: string
      if (kind === 'agent') {
        id = add(
          {
            shape: 'card',
            tone: 'agent',
            glyph: 'agent',
            kindLabel: 'Agent',
            lane: 'agents',
            title,
            detail:
              clip(describeReferences(str(body.task), loops), DETAIL_MAX) ||
              resolve(definition, body.agent),
            parent,
            openable: true,
          },
          name,
          meta,
        )
        join(current, id)
      } else if (kind === 'call') {
        const callName = str(body.call) || str(body.action)
        const service = serviceOf(callName)
        const approval = describeApproval(body.approval)
        let from = current
        meta.gated = approval !== null
        if (approval) {
          const gate = add(
            {
              shape: 'gate',
              tone: 'person',
              glyph: 'approval',
              kindLabel: 'Approval',
              lane: approvalLane(body.approval),
              title: approval.title,
              detail: `before ${clip(title, 32)}`,
              parent,
              openable: true,
            },
            `${name}~gate`,
            { path, stepKey: name, gate: true },
          )
          join(current, gate)
          from = [{ id: gate }]
        }
        id = add(
          {
            shape: 'card',
            tone: 'action',
            glyph: 'action',
            kindLabel: CALL_LABELS[callName] ?? (service || 'Action'),
            lane: 'actions',
            logo: service || undefined,
            title,
            detail: clip(callName, DETAIL_MAX),
            parent,
            openable: true,
          },
          name,
          meta,
        )
        join(from, id)
      } else if (kind === 'human') {
        id = add(
          {
            shape: 'card',
            tone: 'person',
            glyph: 'person',
            kindLabel: 'Person step',
            lane: 'people',
            title,
            detail: `Waits for ${clip(resolve(definition, body.human), 48)}`,
            parent,
            openable: true,
          },
          name,
          meta,
        )
        join(current, id)
      } else if (kind === 'workflow') {
        id = add(
          {
            shape: 'stack',
            tone: 'action',
            glyph: 'workflow',
            kindLabel: 'Nested workflow',
            lane: 'actions',
            title,
            detail: clip(str(body.workflow), DETAIL_MAX),
            parent,
            openable: true,
          },
          name,
          meta,
        )
        join(current, id)
      } else {
        id = add(
          {
            shape: 'card',
            tone: 'flow',
            glyph: 'check',
            kindLabel: 'Check',
            lane: 'checks',
            title,
            detail: `Skips repeats of the same ${clip(str(body.by).replace(/^\$/, ''), 40)}`,
            parent,
            openable: true,
          },
          name,
          meta,
        )
        join(current, id)
      }
      current = [{ id }]
    }
    return current
  }

  const trigger = isObj(definition.trigger) ? definition.trigger : {}
  const start = add(
    {
      shape: 'card',
      tone: 'trigger',
      glyph: typeof trigger.schedule === 'string' ? 'schedule' : 'start',
      kindLabel: 'Starts',
      lane:
        typeof trigger.schedule === 'string' || trigger.webhook === true || isObj(trigger.event)
          ? undefined
          : 'people',
      title: triggerText(definition),
    },
    '~trigger',
    { path: '' },
  )
  walk(items(definition.do), [{ id: start }], undefined, '')
  return { nodes, edges, info }
}

const RANK: Record<string, number> = { failed: 4, 'needs-you': 3, running: 2 }
const WAITING_FOR_PERSON = new Set(['waiting_for_approval'])
const NOT_SENT = new Set(['waiting_for_approval', 'rejected'])
const DECIDED = new Set(['running', 'succeeded', 'failed', 'outcome_unknown'])

function worst(states: readonly string[]): FlowStatus | undefined {
  let top: { tone: StatusTone; label: string } | undefined
  let finished = false
  let skipped = false
  for (const state of states) {
    if (state === 'pending') continue
    if (state === 'succeeded') {
      finished = true
      continue
    }
    if (state === 'skipped') {
      skipped = true
      continue
    }
    const mark = stepMark({ state })
    if (!top || (RANK[mark.tone] ?? 0) > (RANK[top.tone] ?? 0)) top = mark
  }
  if (top) return { tone: top.tone, label: top.label }
  if (finished) return { tone: 'stopped', label: FINISHED_WORD, finished: true }
  if (skipped) return { ...stepMark({ state: 'skipped' }), skipped: true }
  return undefined
}

export type OverlayStep = Pick<RunStep, 'step_path' | 'state'> & {
  decision?: RunStep['decision']
  approved?: boolean
}

const refused = (step: OverlayStep): boolean =>
  step.state === 'rejected' || step.decision?.rejected === true

export function overlayFor(
  model: DiagramModel,
  steps: readonly OverlayStep[],
): Record<string, FlowStatus> {
  const out: Record<string, FlowStatus> = {}
  for (const node of model.nodes) {
    const meta = model.info.get(node.id)
    if (!meta?.stepKey) continue
    const mine = steps.filter((s) => s.step_path === meta.stepKey)
    if (mine.length === 0) continue
    let status: FlowStatus | undefined
    if (meta.gate) {
      if (mine.some((s) => WAITING_FOR_PERSON.has(s.state)))
        status = { ...stepMark({ state: 'waiting_for_approval' }) }
      else if (mine.some(refused)) status = { ...stepMark({ state: 'rejected' }) }
      else if (mine.some((s) => stepState(s) === 'cancelled' && !s.approved))
        status = { ...stepMark({ state: 'cancelled' }) }
      else if (mine.some((s) => DECIDED.has(stepState(s)) || s.approved))
        status = { tone: 'stopped', label: FINISHED_WORD, finished: true }
    } else {
      const sent = meta.gated ? mine.filter((s) => !NOT_SENT.has(s.state) && !refused(s)) : mine
      status = worst(sent.map(stepState))
    }
    if (status) out[node.id] = status
  }
  if (Object.keys(out).length > 0) {
    const first = model.nodes[0]
    if (first) out[first.id] = { tone: 'stopped', label: FINISHED_WORD, finished: true }
  }
  return out
}
