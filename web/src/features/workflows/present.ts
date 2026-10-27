import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type { Definition, WorkflowCheck, WorkflowConsent, WorkflowStateKind, Viewer } from './types'

type Obj = Record<string, unknown>

const isObj = (value: unknown): value is Obj =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const str = (value: unknown): string => (typeof value === 'string' ? value : '')
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

export const DEPUTY_RESUMABLE = ['owner_request', 'failure_threshold'] as const
export const MAX_DEPUTY_DAYS = 366

const PAUSE_WORDS: Record<string, string> = {
  trashed: 'it was moved to the bin',
  ownership_transfer: 'it was handed to a new owner',
  owner_left: 'its owner left',
  consent_revoked: 'a consent it relies on was withdrawn',
  failure_threshold: 'it failed too many times in a row',
  owner_request: 'the owner paused it',
}

export function pauseReasonText(reason: string | null | undefined): string {
  if (!reason) return ''
  return PAUSE_WORDS[reason] ?? sentenceWord(reason).toLowerCase()
}

export interface WorkflowState {
  kind: WorkflowStateKind
  tone: StatusTone
  label: string
}

export function workflowState(row: {
  active_version?: number | null
  paused_reason?: string | null
  paused?: { reason: string } | null
}): WorkflowState {
  const paused = Boolean(row.paused_reason || row.paused)
  if (paused) return { kind: 'paused', tone: 'paused', label: 'Paused' }
  if (row.active_version) return { kind: 'active', tone: 'ready', label: 'Active' }
  return { kind: 'draft', tone: 'draft', label: 'Draft' }
}

export function humanize(name: string): string {
  return sentenceWord(name.replace(/[-_]+/g, ' '))
}

export function triggerText(definition: Definition | null | undefined): string {
  const trigger = definition?.trigger
  if (!isObj(trigger)) return 'Starts when someone runs it'
  if (typeof trigger.schedule === 'string') {
    const schedule = trigger.schedule.trim()
    const every = /^every\s+(\d+)\s*(m|h)$/i.exec(schedule)
    if (every) {
      const count = Number(every[1])
      const unit = every[2]!.toLowerCase() === 'h' ? 'hour' : 'minute'
      return count === 1 ? `Runs every ${unit}` : `Runs every ${count} ${unit}s`
    }
    return schedule.toLowerCase().startsWith('cron')
      ? `Runs on the schedule ${schedule.slice(4).trim()}`
      : `Runs ${schedule}`
  }
  return 'Starts when someone runs it'
}

function bindingValue(definition: Definition, ref: string): string {
  const match = /^\$bindings\.([a-z][a-z0-9_]*)$/.exec(ref)
  if (!match) return ref
  const entry = isObj(definition.bindings) ? definition.bindings[match[1]!] : undefined
  if (!isObj(entry)) return ref
  for (const [kind, value] of Object.entries(entry)) {
    if (kind !== 'owner' && typeof value === 'string') return value
  }
  return ref
}

function resolve(definition: Definition, value: unknown): string {
  const text = str(value)
  return text.startsWith('$bindings.') ? bindingValue(definition, text) : text
}

function clip(text: string, max: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > max ? `${flat.slice(0, max - 1).trimEnd()}…` : flat
}

function approvalText(value: unknown): string {
  const parts = (Array.isArray(value) ? value : value === undefined ? [] : [value]).map(str)
  const spoken = parts.filter((part) => part && part !== 'none')
  return spoken.length === 0 ? 'no approval needed' : `approved by ${spoken.join(' and ')}`
}

export type StepKind =
  | 'agent'
  | 'call'
  | 'human'
  | 'workflow'
  | 'dedupe'
  | 'switch'
  | 'fork'
  | 'loop'
  | 'rework'
  | 'group'

export type Lane = 'people' | 'agents' | 'checks' | 'actions'

export const LANES: readonly { id: Lane; title: string }[] = [
  { id: 'people', title: 'People' },
  { id: 'agents', title: 'Agents' },
  { id: 'checks', title: 'Checks' },
  { id: 'actions', title: 'Actions' },
]

const KIND_LANE: Record<StepKind, Lane> = {
  agent: 'agents',
  call: 'actions',
  human: 'people',
  workflow: 'actions',
  dedupe: 'checks',
  switch: 'checks',
  fork: 'checks',
  loop: 'checks',
  rework: 'checks',
  group: 'checks',
}

export interface StepSummary {
  path: string
  kind: StepKind
  text: string
}

function stepKind(body: Obj): StepKind {
  if ('agent' in body) return 'agent'
  if ('call' in body || 'action' in body) return 'call'
  if ('human' in body) return 'human'
  if ('workflow' in body) return 'workflow'
  if ('by' in body) return 'dedupe'
  if ('switch' in body) return 'switch'
  if ('fork' in body) return 'fork'
  if ('for' in body) return 'loop'
  if ('rework' in body) return 'rework'
  return 'group'
}

function describe(definition: Definition, kind: StepKind, body: Obj): string {
  switch (kind) {
    case 'agent': {
      const task = clip(str(body.task), 140)
      const who = resolve(definition, body.agent)
      return task ? `Agent ${who} works on: ${task}` : `Agent ${who} works on this step`
    }
    case 'call':
      return `Calls ${str(body.call) || str(body.action)}, ${approvalText(body.approval)}`
    case 'human':
      return `Waits for ${resolve(definition, body.human)} to answer`
    case 'workflow':
      return `Runs the workflow ${str(body.workflow)}`
    case 'dedupe':
      return `Skips repeats of the same ${clip(str(body.by).replace(/^\$/, ''), 60)}`
    case 'switch':
      return `Chooses between ${list(body.switch).length} cases`
    case 'fork': {
      const names = Object.keys(isObj(body.fork) ? body.fork : {})
      return `Runs ${names.length} branches at the same time: ${names.map(humanize).join(', ')}`
    }
    case 'loop': {
      const loop = isObj(body.for) ? body.for : {}
      return `Repeats up to ${typeof loop.max_iterations === 'number' ? loop.max_iterations : '?'} times`
    }
    case 'rework': {
      const block = isObj(body.rework) ? body.rework : {}
      return `Goes back to its start with the reason when an approval inside is rejected, up to ${typeof block.max_repeats === 'number' ? block.max_repeats : '?'} times`
    }
    default:
      return 'Runs its steps in order'
  }
}

function items(steps: unknown): [string, Obj][] {
  const out: [string, Obj][] = []
  for (const item of list(steps)) {
    if (!isObj(item)) continue
    for (const [name, body] of Object.entries(item)) if (isObj(body)) out.push([name, body])
  }
  return out
}

function children(body: Obj): [string, [string, Obj][]][] {
  const out: [string, [string, Obj][]][] = []
  if (Array.isArray(body.do)) out.push(['', items(body.do)])
  for (const [index, entry] of list(body.switch).entries()) {
    if (!isObj(entry)) continue
    const label = typeof entry.when === 'string' ? entry.when : `case ${index + 1}`
    if (Array.isArray(entry.do)) out.push([label, items(entry.do)])
    if (Array.isArray(entry.default)) out.push(['otherwise', items(entry.default)])
  }
  if (isObj(body.fork)) {
    for (const [name, branch] of Object.entries(body.fork))
      if (isObj(branch)) out.push([name, [[name, branch]]])
  }
  if (isObj(body.for) && Array.isArray(body.for.do)) out.push(['', items(body.for.do)])
  if (isObj(body.rework) && Array.isArray(body.rework.do)) out.push(['', items(body.rework.do)])
  return out
}

export function summarizeSteps(definition: Definition): StepSummary[] {
  const out: StepSummary[] = []
  const visit = (entries: [string, Obj][], prefix: string) => {
    for (const [name, body] of entries) {
      const kind = stepKind(body)
      const path = prefix ? `${prefix} › ${humanize(name)}` : humanize(name)
      if (kind !== 'group' || !Array.isArray(body.do)) {
        out.push({ path, kind, text: describe(definition, kind, body) })
      }
      for (const [, nested] of children(body)) visit(nested, path)
    }
  }
  visit(items(definition.do), '')
  return out
}

export interface FlowCounts {
  steps: number
  agents: number
  actions: number
  people: number
}

export function countSteps(summary: readonly StepSummary[]): FlowCounts {
  const count = (kinds: StepKind[]) => summary.filter((s) => kinds.includes(s.kind)).length
  return {
    steps: summary.length,
    agents: count(['agent']),
    actions: count(['call', 'workflow']),
    people: count(['human']),
  }
}

export interface FlowNode {
  id: string
  lane: Lane
  label: string
  shape: 'box' | 'round' | 'diamond'
}

export interface FlowEdge {
  from: string
  to: string
  label?: string
  dashed?: boolean
}

interface Link {
  id: string
  label?: string
}

const LABEL_MAX = 44

function safe(text: string): string {
  return clip(
    text
      .replace(/["`]/g, "'")
      .replace(/[<>[\]{}()|#;\\]/g, ' ')
      .replace(/\$/g, ''),
    LABEL_MAX,
  )
}

export function flowGraph(definition: Definition): { nodes: FlowNode[]; edges: FlowEdge[] } {
  const nodes: FlowNode[] = []
  const edges: FlowEdge[] = []
  let counter = 0
  const node = (lane: Lane, label: string, shape: FlowNode['shape'] = 'box'): string => {
    const id = `n${counter++}`
    nodes.push({ id, lane, label: safe(label), shape })
    return id
  }
  const join = (from: Link[], to: string) => {
    for (const link of from) edges.push({ from: link.id, to, label: link.label })
  }

  const walk = (entries: [string, Obj][], prevs: Link[]): Link[] => {
    let current = prevs
    for (const [name, body] of entries) {
      const kind = stepKind(body)
      if (kind === 'group') {
        current = walk(items(body.do), current)
        continue
      }
      if (kind === 'switch') {
        const decision = node('checks', `${humanize(name)}?`, 'diamond')
        join(current, decision)
        const exits: Link[] = []
        let endsHere = false
        for (const [index, entry] of list(body.switch).entries()) {
          if (!isObj(entry)) continue
          if (Array.isArray(entry.do)) {
            const when = typeof entry.when === 'string' ? entry.when : `case ${index + 1}`
            exits.push(...walk(items(entry.do), [{ id: decision, label: safe(when) }]))
          }
          if ('default' in entry) {
            if (Array.isArray(entry.default))
              exits.push(...walk(items(entry.default), [{ id: decision, label: 'otherwise' }]))
            else endsHere = true
          }
        }
        const hasDefault = list(body.switch).some((entry) => isObj(entry) && 'default' in entry)
        if (endsHere || !hasDefault) {
          const end = node('checks', 'End', 'round')
          edges.push({ from: decision, to: end, label: 'otherwise' })
        }
        current = exits
        continue
      }
      if (kind === 'fork') {
        const start = node('checks', `${humanize(name)}: at the same time`, 'round')
        join(current, start)
        const exits: Link[] = []
        for (const [branch, branchBody] of Object.entries(isObj(body.fork) ? body.fork : {})) {
          if (isObj(branchBody)) exits.push(...walk([[branch, branchBody]], [{ id: start }]))
        }
        current = exits
        continue
      }
      if (kind === 'loop') {
        const loop = isObj(body.for) ? body.for : {}
        const max = typeof loop.max_iterations === 'number' ? loop.max_iterations : '?'
        const head = node('checks', `${humanize(name)}: repeat up to ${max} times`, 'round')
        join(current, head)
        const exits = walk(items(loop.do), [{ id: head }])
        for (const exit of exits) edges.push({ from: exit.id, to: head, dashed: true })
        current = [{ id: head, label: 'when done' }]
        continue
      }
      if (kind === 'rework') {
        const block = isObj(body.rework) ? body.rework : {}
        const max = typeof block.max_repeats === 'number' ? block.max_repeats : '?'
        const head = node('checks', `${humanize(name)}: rework up to ${max} times`, 'round')
        join(current, head)
        const exits = walk(items(block.do), [{ id: head }])
        for (const exit of exits) edges.push({ from: exit.id, to: head, label: 'rejected', dashed: true })
        current = exits.length > 0 ? exits : [{ id: head }]
        continue
      }
      const id = node(KIND_LANE[kind], humanize(name))
      join(current, id)
      current = [{ id }]
    }
    return current
  }

  const start = node('people', triggerText(definition), 'round')
  walk(items(definition.do), [{ id: start }])
  return { nodes, edges }
}

export function buildFlow(definition: Definition): string {
  const { nodes, edges } = flowGraph(definition)
  const lines = ['flowchart LR']
  for (const lane of LANES) {
    const inLane = nodes.filter((n) => n.lane === lane.id)
    if (inLane.length === 0) continue
    lines.push(`  subgraph ${lane.id}["${lane.title}"]`)
    for (const n of inLane) {
      const open = n.shape === 'diamond' ? '{"' : n.shape === 'round' ? '(["' : '["'
      const close = n.shape === 'diamond' ? '"}' : n.shape === 'round' ? '"])' : '"]'
      lines.push(`    ${n.id}${open}${n.label}${close}`)
    }
    lines.push('  end')
  }
  for (const edge of edges) {
    const arrow = edge.dashed ? '-.->' : '-->'
    lines.push(
      edge.label
        ? `  ${edge.from} ${edge.dashed ? '-. ' : '-- '}"${edge.label}"${edge.dashed ? ' .->' : ' -->'} ${edge.to}`
        : `  ${edge.from} ${arrow} ${edge.to}`,
    )
  }
  return lines.join('\n')
}

export interface CheckStats {
  problems: number
  unknown: number
  ok: number
}

export function checkStats(checks: readonly WorkflowCheck[]): CheckStats {
  return {
    problems: checks.filter((c) => c.status === 'red').length,
    unknown: checks.filter((c) => c.status === 'unknown').length,
    ok: checks.filter((c) => c.status === 'ok').length,
  }
}

export function checkStatus(check: WorkflowCheck): { tone: StatusTone; label: string } {
  if (check.status === 'ok') return { tone: 'ready', label: 'OK' }
  if (check.status === 'unknown') return { tone: 'needs-you', label: 'Unknown' }
  return { tone: 'failed', label: 'Problem' }
}

export function checkTitle(check: WorkflowCheck): string {
  return humanize(check.code)
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`
}

export interface ConsentRequest {
  connection: string
  operations: string[]
  expires: string | null
}

export function consentRequestsFor(
  definition: Definition | null | undefined,
  viewer: Pick<Viewer, 'email'>,
): ConsentRequest[] {
  if (!definition || !viewer.email) return []
  const mine = viewer.email.trim().toLowerCase()
  const out: ConsentRequest[] = []
  for (const entry of list(definition.consents)) {
    if (!isObj(entry)) continue
    const person = resolve(definition, entry.person).trim().toLowerCase()
    if (person !== mine) continue
    const connection = str(entry.connection)
    const operations = list(entry.operations).map(str).filter(Boolean)
    if (!connection || operations.length === 0) continue
    out.push({ connection, operations, expires: str(entry.expires) || null })
  }
  return out
}

export function isLive(consent: WorkflowConsent): boolean {
  return consent.live === true && !consent.revoked_at
}

export function consentStatus(consent: WorkflowConsent): { tone: StatusTone; label: string } {
  if (consent.revoked_at) return { tone: 'stopped', label: 'Withdrawn' }
  if (consent.live === false) return { tone: 'stopped', label: 'Expired' }
  if (consent.reactivation_required) return { tone: 'needs-you', label: 'Needs activation again' }
  return { tone: 'ready', label: 'Given' }
}

export function operationsOf(consent: WorkflowConsent): string[] {
  const scope = consent.scope as { operations?: unknown }
  return list(scope.operations).map(str).filter(Boolean)
}

export function personLabel(
  name: string | null | undefined,
  email: string | null | undefined,
  id: string | null | undefined,
  viewer: Pick<Viewer, 'id'>,
): string {
  if (id && viewer.id === id) return 'You'
  return name?.trim() || email || 'Unknown person'
}

export function endOfDay(date: Date): string {
  const end = new Date(date)
  end.setHours(23, 59, 59, 0)
  return end.toISOString()
}

export function deputyDateBounds(now: Date): { earliest: Date; latest: Date } {
  const earliest = new Date(now)
  earliest.setDate(earliest.getDate() + 1)
  const latest = new Date(now)
  latest.setDate(latest.getDate() + MAX_DEPUTY_DAYS - 1)
  return { earliest, latest }
}

export function canResume(
  state: WorkflowState,
  reason: string | null,
  role: 'owner' | 'deputy' | 'none',
): boolean {
  if (state.kind !== 'paused') return false
  if (role === 'owner') return true
  return role === 'deputy' && (DEPUTY_RESUMABLE as readonly string[]).includes(reason ?? '')
}
