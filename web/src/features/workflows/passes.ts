import { durationText } from '../../patterns/moment'
import { pluralize } from '../../patterns/pluralize'
import { STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import type { DiagramModel } from './diagram'
import { clip, humanize, isObj, items, list, resolve, stepKind, str, type Obj } from './present'
import { okWordsAnswer, personDecisionAnswer, verdictWord } from './taskAnswer'
import { approvalOf, stepMark, stepState, triggerLabel } from './runs'
import type { AgentRunRef, Definition, RunStep } from './types'

const LOUD: ReadonlySet<StatusTone> = new Set([
  'needs-you',
  'waiting',
  'failed',
  'running',
  'stuck',
])
const FINISHED = new Set(['succeeded', 'failed'])
const NOT_REACHED = new Set(['pending', 'skipped'])
const LINE_MAX = 90
const MACHINE_REF = /^[\w-]{12,}:\d+$/

function plain(text: string): string {
  return text
    .replace(/[*_`#>]+/g, '')
    .replace(/^\s*[-+]\s+/gm, '')
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\s+/g, ' ')
    .trim()
}

export interface PassSide {
  nodeId: string
  title: string
  who: string
  step: RunStep | null
}

export interface Pass {
  id: string
  edges: number[]
  from: PassSide
  to: PassSide
  what: string
  at: string | null
  state: { tone: StatusTone; label: string }
}

export interface PassRun {
  trigger_kind?: string | null
  initiator_name?: string | null
  started_at?: string | null
  created_at?: string | null
}

interface Crossing {
  from: string
  to: string
  edges: number[]
}

export function findBody(definition: Definition, key: string): Obj | null {
  const visit = (entries: [string, Obj][]): Obj | null => {
    for (const [name, body] of entries) {
      if (name === key) return body
      const nested: [string, Obj][] = [
        ...items(body.do),
        ...list(body.switch).flatMap((entry) =>
          isObj(entry) ? [...items(entry.do), ...items(entry.default)] : [],
        ),
        ...(isObj(body.fork)
          ? Object.entries(body.fork).filter((pair): pair is [string, Obj] => isObj(pair[1]))
          : []),
        ...(isObj(body.for) ? items(body.for.do) : []),
        ...(isObj(body.rework) ? items(body.rework.do) : []),
      ]
      const found = visit(nested)
      if (found) return found
    }
    return null
  }
  return visit(items(definition.do))
}

export function fieldNames(body: Obj | null): string[] {
  const schema = body?.output_schema
  if (!isObj(schema)) return []
  return Object.keys(schema).map((key) => (key.endsWith('?') ? key.slice(0, -1) : key))
}

function crossings(model: DiagramModel, start: string | undefined): Crossing[] {
  const actor = new Set<string>()
  for (const node of model.nodes) {
    const meta = model.info.get(node.id)
    if (meta?.stepKey && !meta.gate) actor.add(node.id)
  }
  if (start) actor.add(start)
  const edges = model.edges.flatMap((edge, index) =>
    edge.reference ? [] : [{ from: edge.from, to: edge.to, index }],
  )
  const kidsOf = (id: string) => model.nodes.filter((node) => node.parent === id).map((n) => n.id)
  const entries = (id: string, seen: Set<string> = new Set()): string[] => {
    if (actor.has(id)) return [id]
    if (seen.has(id)) return []
    seen.add(id)
    const kids = kidsOf(id)
    if (kids.length > 0) {
      const inside = new Set(kids)
      return kids
        .filter((kid) => !edges.some((edge) => edge.to === kid && inside.has(edge.from)))
        .flatMap((kid) => entries(kid, seen))
    }
    return edges.filter((edge) => edge.from === id).flatMap((edge) => entries(edge.to, seen))
  }
  const exits = (id: string, seen: Set<string> = new Set()): string[] => {
    if (actor.has(id)) return [id]
    if (seen.has(id)) return []
    seen.add(id)
    const kids = kidsOf(id)
    if (kids.length > 0) {
      const inside = new Set(kids)
      return kids
        .filter((kid) => !edges.some((edge) => edge.from === kid && inside.has(edge.to)))
        .flatMap((kid) => exits(kid, seen))
    }
    return edges.filter((edge) => edge.to === id).flatMap((edge) => exits(edge.from, seen))
  }
  const found = new Map<string, Crossing>()
  for (const edge of edges) {
    for (const from of exits(edge.from)) {
      for (const to of entries(edge.to)) {
        const key = `${from}>${to}`
        const known = found.get(key)
        if (known) known.edges.push(edge.index)
        else found.set(key, { from, to, edges: [edge.index] })
      }
    }
  }
  return [...found.values()]
}

function startTitle(run: PassRun, title: string): string {
  if (run.trigger_kind === 'manual') return 'Started by hand'
  if (run.trigger_kind === 'rerun' || run.trigger_kind === 'replay') {
    return triggerLabel(run.trigger_kind)
  }
  return title
}

export function withRunStart<T extends { id: string; title: string }>(
  nodes: readonly T[],
  startId: string | undefined,
  run: PassRun,
): T[] {
  return nodes.map((node) => {
    if (node.id !== startId) return node
    const title = startTitle(run, node.title)
    return title === node.title ? node : { ...node, title }
  })
}

function startWho(run: PassRun): string {
  if (run.trigger_kind === 'schedule') return 'Schedule'
  if (run.initiator_name) return `Started by ${run.initiator_name}`
  return run.trigger_kind ? humanize(run.trigger_kind) : 'Started on its own'
}

function whoOf(
  definition: Definition,
  body: Obj | null,
  detail: string | undefined,
  step: RunStep | null,
  agentRuns: Readonly<Record<string, AgentRunRef>> | undefined,
): string {
  const kind = body ? stepKind(body) : null
  if (kind === 'agent') {
    const ref = step ? agentRuns?.[step.id] : undefined
    return ref?.agent_name ?? ref?.agent_slug ?? 'An agent'
  }
  if (kind === 'human') {
    return step?.waits_for?.name ?? detail?.replace(/^Waits for /, '') ?? 'A person'
  }
  if (kind === 'call' && body) {
    const call = str(body.call) || str(body.action)
    if (call === 'tool.read' || call === 'tool.write') {
      const input = isObj(body.input) ? body.input : {}
      return resolve(definition, input.connection) || 'A connection'
    }
  }
  return 'Built-in step'
}

function chosenCase(step: RunStep): boolean {
  const chosen = step.decision?.case
  return typeof chosen === 'number' || typeof chosen === 'string'
}

const DECIDED_STATES = new Set(['running', 'cancelled'])

function settledDecision(step: RunStep): boolean {
  return DECIDED_STATES.has(stepState(step)) && chosenCase(step)
}

export function handoffState(step: RunStep): { tone: StatusTone; label: string } {
  if (settledDecision(step)) return { tone: 'stopped', label: HANDED_OVER }
  const approval = approvalOf(step)
  if (approval && approval.outcome !== 'approved')
    return {
      tone: 'stopped',
      label: approval.outcome === 'expired' ? STATUS_WORDS.stopped : 'Refused',
    }
  const mark = stepMark(step)
  if (mark.tone === 'waiting') return { tone: 'waiting', label: STATUS_WORDS.waiting }
  if (LOUD.has(mark.tone)) return mark
  const state = stepState(step)
  if (state === 'cancelled') return { tone: 'stopped', label: STATUS_WORDS.stopped }
  return { tone: 'stopped', label: state === 'succeeded' ? HANDED_OVER : '' }
}

export const HANDED_OVER = 'Handed over'

const time = (value: string | null | undefined): number => (value ? Date.parse(value) : 0)

export function computePasses(input: {
  model: DiagramModel
  definition: Definition
  steps: readonly RunStep[]
  run: PassRun
  agentRuns?: Readonly<Record<string, AgentRunRef>>
}): Pass[] {
  const { model, definition, steps, run, agentRuns } = input
  const start = model.nodes[0]?.id
  const byKey = new Map<string, RunStep[]>()
  for (const step of [...steps].sort((a, b) => time(a.started_at) - time(b.started_at))) {
    byKey.set(step.step_path, [...(byKey.get(step.step_path) ?? []), step])
  }
  const titleOf = (id: string) => {
    const title = model.nodes.find((node) => node.id === id)?.title ?? ''
    return id === start ? startTitle(run, title) : title
  }
  const detailOf = (id: string) => model.nodes.find((node) => node.id === id)?.detail
  const side = (id: string, step: RunStep | null): PassSide => {
    const key = model.info.get(id)?.stepKey
    const who =
      id === start
        ? startWho(run)
        : whoOf(definition, key ? findBody(definition, key) : null, detailOf(id), step, agentRuns)
    return { nodeId: id, title: titleOf(id), who, step }
  }
  const rows: Pass[] = []
  for (const crossing of crossings(model, start)) {
    const fromKey = model.info.get(crossing.from)?.stepKey
    const toKey = model.info.get(crossing.to)?.stepKey
    if (!toKey) continue
    const senders = crossing.from === start || !fromKey ? [] : (byKey.get(fromKey) ?? [])
    const what = titleOf(crossing.from)
    for (const receiver of byKey.get(toKey) ?? []) {
      if (NOT_REACHED.has(receiver.state)) continue
      let sender: RunStep | null = null
      if (crossing.from === start) {
        if (receiver.branch !== '') continue
      } else {
        sender =
          senders.find(
            (candidate) =>
              candidate.branch === receiver.branch &&
              candidate.iteration === receiver.iteration &&
              ((FINISHED.has(candidate.state) && stepState(candidate) !== 'cancelled') ||
                settledDecision(candidate)),
          ) ?? null
        if (!sender) continue
      }
      rows.push({
        id: `${crossing.from}>${crossing.to}:${sender?.id ?? 'start'}:${receiver.id}`,
        edges: crossing.edges,
        from: side(crossing.from, sender),
        to: side(crossing.to, receiver),
        what,
        at: receiver.started_at ?? sender?.finished_at ?? run.started_at ?? run.created_at ?? null,
        state: handoffState(receiver),
      })
    }
  }
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => time(b.row.at) - time(a.row.at) || b.index - a.index)
    .map(({ row }) => row)
}

export const waitsForViewer = (row: Pass): boolean => row.to.step?.waits_for?.you === true

export function youFirst(rows: readonly Pass[]): Pass[] {
  return [...rows.filter(waitsForViewer), ...rows.filter((row) => !waitsForViewer(row))]
}

export function openPass(rows: readonly Pass[], picked: string | null | undefined): string | null {
  if (picked !== undefined) return picked
  return rows.find(waitsForViewer)?.id ?? null
}

const MACHINE_KEY = /^(version|revision|etag|id|.*_id|.*Id)$/i

export function resultLine(step: RunStep | null): string {
  if (!step) return ''
  const error = step.decision?.error
  if (typeof error === 'string' && error.trim()) return clip(error, LINE_MAX)
  const output = step.output
  if (typeof output === 'string' && output.trim()) return clip(plain(output), LINE_MAX)
  if (isObj(output)) {
    const said = okWordsAnswer(output, step.step_path)
    if (said !== null) return clip(said, LINE_MAX)
    const text = Object.values(output).find(
      (value): value is string =>
        typeof value === 'string' && value.trim() !== '' && !MACHINE_REF.test(value),
    )
    if (text) {
      const word = verdictWord(text, step.step_path)
      return clip(word ?? plain(text), LINE_MAX)
    }
    if (output.simulated === true) {
      const rest = Object.fromEntries(Object.entries(output).filter(([key]) => key !== 'simulated'))
      const verdict = personDecisionAnswer(rest, step.step_path)?.verdict
      return verdict ? `Simulated: ${verdict}` : 'Simulated: nothing was changed'
    }
    const scalar = Object.entries(output).find(
      ([key, value]) =>
        (typeof value === 'number' || typeof value === 'boolean') && !MACHINE_KEY.test(key),
    )
    if (scalar) return clip(`${humanize(scalar[0])} ${String(scalar[1])}`, LINE_MAX)
    const names = Object.keys(output).filter((key) => !MACHINE_KEY.test(key))
    if (names.length > 0) return clip(names.join(', '), LINE_MAX)
  }
  return stepMark(step).label
}

const SHORT_WORDS = 12

function wordCount(text: string): number {
  return text.trim().split(/\s+/).filter(Boolean).length
}

function joined(parts: readonly string[]): string {
  if (parts.length < 2) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

function lower(text: string): string {
  return text.charAt(0).toLowerCase() + text.slice(1)
}

export function outputSummary(output: unknown): string | null {
  if (typeof output === 'string') {
    return output.trim() ? `Returned ${pluralize(wordCount(output), 'word')}.` : null
  }
  if (!isObj(output)) return null
  if (Array.isArray(output.rows) && Array.isArray(output.columns)) {
    const text = `Returned ${pluralize(output.rows.length, 'row')}`
    return output.truncated === true ? `${text}, and more were left out.` : `${text}.`
  }
  const parts: string[] = []
  for (const [name, value] of Object.entries(output)) {
    const label = lower(humanize(name))
    if (value === false) continue
    if (typeof value === 'string') {
      if (!value.trim() || MACHINE_REF.test(value)) continue
      const words = wordCount(value)
      parts.push(
        words > SHORT_WORDS
          ? `${label} (${pluralize(words, 'word')})`
          : `${label} “${clip(value, 40)}”`,
      )
    } else if (typeof value === 'number' || typeof value === 'boolean') {
      parts.push(`${label} ${String(value)}`)
    } else if (Array.isArray(value)) {
      parts.push(`${label} (${pluralize(value.length, 'item')})`)
    }
  }
  if (parts.length === 0) return null
  const sentence = `Returned ${joined(parts)}`
  return /[.!?…]”?$/.test(sentence) ? sentence : `${sentence}.`
}

export function tookText(step: RunStep | null): string | null {
  if (!step?.started_at || !step.finished_at) return null
  return durationText(time(step.finished_at) - time(step.started_at))
}
