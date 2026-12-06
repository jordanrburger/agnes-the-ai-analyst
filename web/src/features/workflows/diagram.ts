import { DONE_WORD, type StatusTone } from '../../patterns/statusWords'
import type {
  FlowEdgeSpec,
  FlowGlyph,
  FlowLane,
  FlowNodeSpec,
  FlowStatus,
} from '../../patterns/flowLayout'
import {
  APP_JOB,
  answeredBy,
  appJobSentence,
  clip,
  humanize,
  isObj,
  list,
  resolve,
  stepKind,
  stepLabel,
  titlesOf,
  str,
  triggerText,
  type Obj,
} from './present'
import { describeCondition } from './conditions'
import { describeApproval, describeReferences, loopScope } from './plain'
import { pluralize } from '../../patterns/pluralize'
import { stepMark, stepState } from './runs'
import type { Definition, RunStep } from './types'
import { currentBrand } from '../../brand'

function repeatText(max: number | string, verb: string): string {
  if (max === 1) return `${verb} once`
  return typeof max === 'number'
    ? `${verb} up to ${pluralize(max, 'time')}`
    : `${verb} up to ${max} times`
}

export interface DiagramInfo {
  path: string
  stepKey?: string
  gate?: boolean
  gated?: boolean
  validatorPath?: string
  outcomes?: Readonly<Record<string, string | null>>
  outcomeWords?: Readonly<Record<string, string>>
}

export interface ListRef {
  owner: string | null
  part: 'do' | `case:${number}` | 'default'
}

export interface Slot {
  id: string
  list: ListRef
  after: string | null
  label: string
}

export interface DiagramModel {
  nodes: FlowNodeSpec[]
  edges: FlowEdgeSpec[]
  info: Map<string, DiagramInfo>
  slots: Slot[]
}

export interface ActionInfo {
  title: string
  icon?: string | null
  service?: string | null
}

export interface DiagramOptions {
  edit?: boolean
  selectable?: boolean
  openRepeats?: boolean
  appNames?: ReadonlyMap<string, string>
  actions?: ReadonlyMap<string, ActionInfo>
}

const ACTION_GLYPHS: Readonly<Record<string, FlowGlyph>> = {
  data: 'database',
  connection: 'plug',
  web: 'globe',
  email: 'mail',
  phone: 'phone',
  slack: 'message',
  jira: 'ticket',
  linear: 'tasks',
  artifact: 'artifact',
  agent: 'agent',
  app: 'app',
}

interface Link {
  id: string
  label?: string
  title?: string
}

interface Place {
  list: ListRef
  at: string
  start: string
}

export const WORKFLOW_LANES: readonly FlowLane[] = [
  { id: 'people', label: 'People', color: 'violet', glyph: 'person' },
  { id: 'agents', label: 'Agents', color: 'navy', glyph: 'agent' },
  { id: 'checks', label: 'Checks', color: 'amber', glyph: 'decision' },
  {
    id: 'data',
    get label() {
      return `${currentBrand().full} data`
    },
    color: 'aqua',
    glyph: 'database',
  },
  { id: 'artifacts', label: 'Artifacts', color: 'sky', glyph: 'artifact' },
  { id: 'actions', label: 'Actions', color: 'slate', glyph: 'action' },
]

const ACTION_LANES: Readonly<Record<string, string>> = {
  data: 'data',
  artifact: 'artifacts',
}

const TITLE_MAX = 56
const DETAIL_MAX = 88
const WHEN_MAX = 64
const BRANCH_MAX = 36
export const AFTER_DECISION = 'After the decision'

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

function indexed(steps: unknown): [string, Obj, number][] {
  const out: [string, Obj, number][] = []
  for (const [index, item] of list(steps).entries()) {
    if (!isObj(item)) continue
    for (const [name, body] of Object.entries(item)) if (isObj(body)) out.push([name, body, index])
  }
  return out
}

export function diagramModel(definition: Definition, options: DiagramOptions = {}): DiagramModel {
  const edit = options.edit === true
  const selectable = edit || options.selectable === true ? { openable: true } : {}
  const repeatOpen =
    edit || options.selectable === true || options.openRepeats === true ? { openable: true } : {}
  const nodes: FlowNodeSpec[] = []
  const edges: FlowEdgeSpec[] = []
  const info = new Map<string, DiagramInfo>()
  const slots: Slot[] = []
  const taken = new Set<string>()
  let branch: string | undefined
  let loops: ReadonlySet<string> = new Set()

  const unique = (base: string): string => {
    let id = base
    for (let n = 2; taken.has(id); n++) id = `${base}~${n}`
    taken.add(id)
    return id
  }
  const add = (spec: Omit<FlowNodeSpec, 'id'>, base: string, meta: DiagramInfo): string => {
    const id = unique(`n:${base}`)
    nodes.push({ ...spec, id, title: clip(spec.title, TITLE_MAX) })
    info.set(id, meta)
    return id
  }
  const join = (from: readonly Link[], to: string) => {
    for (const link of from) edges.push({ from: link.id, to, label: link.label, title: link.title })
  }
  const slot = (
    place: Place,
    after: string | null,
    afterTitle: string,
    prevs: Link[],
    parent: string | undefined,
    scope?: FlowNodeSpec['scope'],
    decision = false,
  ): Link[] => {
    const id = unique(`slot:${place.list.owner ?? ''}:${place.list.part}:${after ?? '^'}`)
    const label =
      after === null
        ? place.start
        : decision
          ? `Add a step after the decision “${afterTitle}”`
          : scope === 'branch'
            ? `Add a step to “${branch}”, after “${afterTitle}”`
            : `Add a step after “${afterTitle}”`
    slots.push({ id, list: place.list, after, label })
    if (!edit) return prevs
    nodes.push({ id, shape: 'slot', tone: 'flow', glyph: 'add', title: label, parent, scope })
    join(prevs, id)
    return [{ id }]
  }

  const walk = (
    entries: [string, Obj, number][],
    prevs: Link[],
    parent: string | undefined,
    parentPath: string,
    place: Place,
  ): Link[] => {
    let current = slot(place, null, '', prevs, parent, branch !== undefined ? 'branch' : undefined)
    for (const [name, body, index] of entries) {
      current = step(name, body, current, parent, parentPath, `${place.at}[${index}].${name}`)
      const decision = stepKind(body) === 'switch'
      current = slot(
        place,
        name,
        stepLabel(name, body),
        current,
        parent,
        decision ? 'decision' : branch !== undefined ? 'branch' : undefined,
        decision,
      )
    }
    return current
  }

  const step = (
    name: string,
    body: Obj,
    prevs: Link[],
    parent: string | undefined,
    parentPath: string,
    at: string,
  ): Link[] => {
    const kind = stepKind(body)
    const title = stepLabel(name, body)
    const path = parentPath ? `${parentPath} › ${title}` : title
    const start = `Add a step at the start of “${title}”`
    if (kind === 'group') {
      if (!Array.isArray(body.do)) return prevs
      return walk(indexed(body.do), prevs, parent, path, {
        list: { owner: name, part: 'do' },
        at: `${at}.do`,
        start,
      })
    }
    if (kind === 'switch') {
      const decision = add(
        {
          shape: 'pill',
          tone: 'flow',
          glyph: 'decision',
          title: title.endsWith('?') ? title : `${title}?`,
          lane: 'checks',
          parent,
          openable: true,
        },
        name,
        { path, stepKey: name, validatorPath: at },
      )
      join(prevs, decision)
      const pill = nodes.find((node) => node.id === decision)
      if (pill) pill.unit = decision
      const exits: Link[] = []
      let endsHere = false
      const outcomes: Record<string, string | null> = {}
      const outcomeWords: Record<string, string> = {}
      const ending: string[] = []
      const frameOf = (made: Link[]) => {
        const id = made[0]?.id
        return id !== undefined && id !== decision ? id : null
      }
      const framed = (
        steps: [string, Obj, number][],
        entry: Link,
        caption: string,
        place: Place,
      ) => {
        if (!edit && steps.length === 0) return [entry]
        const frame = add(
          {
            shape: 'group',
            tone: 'flow',
            glyph: 'decision',
            title: caption,
            scope: 'branch',
            unit: decision,
            parent,
          },
          `${name}~${place.list.part}`,
          { path },
        )
        join([entry], frame)
        const outerBranch = branch
        branch = caption
        walk(steps, [], frame, path, place)
        branch = outerBranch
        return [{ id: frame }]
      }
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
          const when = clip(said.text, WHEN_MAX)
          const made = framed(
            indexed(entry.do),
            { id: decision, label: when, title: said.exact },
            clip(when, BRANCH_MAX),
            {
              list: { owner: name, part: `case:${index}` },
              at: `${at}.switch[${index}].do`,
              start: `Add a step at the start of “${when}” in “${title}”`,
            },
          )
          exits.push(...made)
          outcomes[index] = frameOf(made)
          outcomeWords[index] = said.text
        }
        if ('default' in entry) {
          outcomeWords[index] = 'otherwise'
          if (Array.isArray(entry.default)) {
            const made = framed(
              indexed(entry.default),
              { id: decision, label: 'otherwise' },
              'otherwise',
              {
                list: { owner: name, part: 'default' },
                at: `${at}.switch[${index}].default`,
                start: `Add a step at the start of “otherwise” in “${title}”`,
              },
            )
            exits.push(...made)
            outcomes[index] = frameOf(made)
          } else {
            endsHere = true
            ending.push(String(index))
          }
        }
      }
      const hasDefault = cases.some((entry) => isObj(entry) && 'default' in entry)
      if (endsHere || !hasDefault) {
        const frame = add(
          {
            shape: 'group',
            tone: 'flow',
            glyph: 'decision',
            title: 'otherwise',
            scope: 'branch',
            unit: decision,
            parent,
          },
          `${name}~otherwise`,
          { path },
        )
        edges.push({ from: decision, to: frame, label: 'otherwise' })
        add(
          { shape: 'end', tone: 'flow', glyph: 'end', title: 'End', parent: frame },
          `${name}~end`,
          { path },
        )
        for (const key of ending) outcomes[key] = frame
        if (!hasDefault) outcomes.none = frame
      } else outcomes.none = null
      const meta = info.get(decision)
      if (meta) info.set(decision, { ...meta, outcomes, outcomeWords })
      if (exits.length === 0) return exits
      const after = add(
        {
          shape: 'pill',
          tone: 'flow',
          glyph: 'decision',
          title: AFTER_DECISION,
          unit: decision,
          parent,
        },
        `${name}~after`,
        { path },
      )
      join(exits, after)
      return [{ id: after }]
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
          ...selectable,
        },
        name,
        { path, stepKey: name, validatorPath: at },
      )
      join(prevs, group)
      for (const [branch, branchBody] of Object.entries(isObj(body.fork) ? body.fork : {})) {
        if (isObj(branchBody)) step(branch, branchBody, [], group, path, `${at}.fork.${branch}`)
      }
      return [{ id: group }]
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
          detail: repeatText(max, 'repeat'),
          parent,
          ...repeatOpen,
        },
        name,
        { path, stepKey: name, validatorPath: at },
      )
      join(prevs, group)
      const outer = loops
      loops = loopScope(outer, loop)
      if (Array.isArray(loop.do))
        walk(indexed(loop.do), [], group, path, {
          list: { owner: name, part: 'do' },
          at: `${at}.for.do`,
          start,
        })
      loops = outer
      return [{ id: group, label: 'when done' }]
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
          detail: `${repeatText(max, 'Repeats')} when rejected`,
          parent,
          ...repeatOpen,
        },
        name,
        { path, stepKey: name, validatorPath: at },
      )
      join(prevs, group)
      if (Array.isArray(block.do))
        walk(indexed(block.do), [], group, path, {
          list: { owner: name, part: 'do' },
          at: `${at}.rework.do`,
          start,
        })
      return [{ id: group, label: 'when done' }]
    }
    const meta: DiagramInfo = { path, stepKey: name, validatorPath: at }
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
            clip(describeReferences(str(body.task), loops, titlesOf(definition)), DETAIL_MAX) ||
            resolve(definition, body.agent),
          parent,
          openable: true,
        },
        name,
        meta,
      )
      join(prevs, id)
    } else if (kind === 'call') {
      const callName = str(body.call) || str(body.action)
      const service = serviceOf(callName)
      const approval = describeApproval(body.approval)
      meta.gated = approval !== null
      const approvalId = approval ? unique(`n:${name}~approval`) : undefined
      if (approvalId) info.set(approvalId, { path, stepKey: name, gate: true })
      const job = callName === APP_JOB ? appJobSentence(body.input, options.appNames) : null
      const titled = typeof body.title === 'string' && body.title.trim() !== ''
      const action = options.actions?.get(callName)
      const what = job ?? action?.title ?? callName
      id = add(
        {
          shape: 'card',
          tone: 'action',
          glyph: job ? 'app' : (ACTION_GLYPHS[action?.icon ?? ''] ?? 'action'),
          kindLabel: job
            ? 'App job'
            : (action?.service ?? CALL_LABELS[callName] ?? (service || 'Action')),
          lane: (!job && ACTION_LANES[action?.icon ?? '']) || 'actions',
          title: job && !titled ? clip(job, TITLE_MAX) : title,
          detail: (what !== title && clip(what, DETAIL_MAX)) || undefined,
          note: approval ? clip(`Approved by: ${approval.who}`, DETAIL_MAX) : undefined,
          noteTarget: approvalId,
          parent,
          openable: true,
        },
        name,
        meta,
      )
      join(prevs, id)
    } else if (kind === 'human') {
      id = add(
        {
          shape: 'card',
          tone: 'person',
          glyph: 'person',
          kindLabel: 'Person step',
          lane: 'people',
          title,
          detail: `${body.answer === 'none' ? 'Tells' : 'Waits for'} ${clip(answeredBy(definition, body), 48)}`,
          parent,
          openable: true,
        },
        name,
        meta,
      )
      join(prevs, id)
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
      join(prevs, id)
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
      join(prevs, id)
    }
    return [{ id }]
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
      ...selectable,
    },
    '~trigger',
    { path: '' },
  )
  walk(indexed(definition.do), [{ id: start }], undefined, '', {
    list: { owner: null, part: 'do' },
    at: 'do',
    start: 'Add a step at the start',
  })
  if (!edit) return { nodes, edges, info, slots }
  const onEdges = slotsOnEdges(nodes, edges, slots)
  return {
    nodes: nodes.filter((node) => !onEdges.has(node.id)),
    edges: insertsOnEdges(edges, onEdges),
    info,
    slots,
  }
}

function slotsOnEdges(
  nodes: readonly FlowNodeSpec[],
  edges: readonly FlowEdgeSpec[],
  slots: readonly Slot[],
): Map<string, string> {
  const isSlot = new Set(nodes.filter((node) => node.shape === 'slot').map((node) => node.id))
  const labels = new Map(slots.map((slot) => [slot.id, slot.label]))
  const out = new Map<string, string>()
  for (const id of isSlot) {
    const outs = edges.filter((edge) => edge.from === id)
    const fed = edges.some((edge) => edge.to === id)
    if (fed && outs.length > 0 && outs.every((edge) => !isSlot.has(edge.to)))
      out.set(id, labels.get(id) ?? '')
  }
  return out
}

function insertsOnEdges(
  edges: readonly FlowEdgeSpec[],
  onEdges: ReadonlyMap<string, string>,
): FlowEdgeSpec[] {
  return edges.flatMap((edge) => {
    if (onEdges.has(edge.from)) return []
    const label = onEdges.get(edge.to)
    if (label === undefined) return [edge]
    const insert = { id: edge.to, label }
    return edges
      .filter((next) => next.from === edge.to)
      .map((next) => ({ ...edge, to: next.to, insert }))
  })
}

const RANK: Record<string, number> = { failed: 5, 'needs-you': 4, waiting: 3, running: 2 }
const WAITING_FOR_PERSON = new Set(['waiting_for_approval'])
const NOT_SENT = new Set(['waiting_for_approval', 'rejected'])

function worst(marked: readonly OverlayMark[]): FlowStatus | undefined {
  let top: { tone: StatusTone; label: string } | undefined
  let finished = false
  let skipped = false
  for (const { state, waits_for } of marked) {
    if (state === 'pending') continue
    if (state === 'succeeded') {
      finished = true
      continue
    }
    if (state === 'skipped') {
      skipped = true
      continue
    }
    const mark = stepMark({ state, waits_for })
    if (!top || (RANK[mark.tone] ?? 0) > (RANK[top.tone] ?? 0)) top = mark
  }
  if (top) return { tone: top.tone, label: top.label }
  if (finished) return { tone: 'ready', label: DONE_WORD, finished: true }
  if (skipped) return { ...stepMark({ state: 'skipped' }), skipped: true }
  return undefined
}

export type OverlayStep = Pick<RunStep, 'step_path' | 'state'> & {
  decision?: RunStep['decision']
  approved?: boolean
  waits_for?: RunStep['waits_for']
}

type OverlayMark = { state: string; waits_for?: RunStep['waits_for'] }

const overlayState = (step: OverlayStep): OverlayMark => ({
  state: step.waits_for && stepState(step) === 'running' ? 'waiting_for_approval' : stepState(step),
  waits_for: step.waits_for,
})

const refused = (step: OverlayStep): boolean =>
  step.state === 'rejected' || step.decision?.rejected === true

const rank = (status: Pick<FlowStatus, 'tone'>): number => RANK[status.tone] ?? 0

function approvalMark(mine: readonly OverlayStep[]): FlowStatus | undefined {
  const waiting = mine.find((s) => WAITING_FOR_PERSON.has(s.state))
  const state = waiting
    ? 'waiting_for_approval'
    : mine.some(refused)
      ? 'rejected'
      : mine.some((s) => stepState(s) === 'cancelled' && !s.approved)
        ? 'cancelled'
        : null
  if (state === null) return undefined
  const mark = stepMark({ state, waits_for: waiting?.waits_for })
  return { tone: mark.tone, label: mark.label }
}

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
    const sent = meta.gated ? mine.filter((s) => !NOT_SENT.has(s.state) && !refused(s)) : mine
    let status = worst(sent.map(overlayState))
    const asked = meta.gated ? approvalMark(mine) : undefined
    if (
      asked &&
      (!status?.tone || status.finished || status.skipped || rank(asked) >= rank(status))
    )
      status = asked
    if (status) out[node.id] = status
  }
  if (Object.keys(out).length > 0) {
    const first = model.nodes[0]
    if (first) out[first.id] = { tone: 'ready', label: DONE_WORD, finished: true }
  }
  return out
}

const inside = (path: string, at: string): boolean =>
  path === at || path.startsWith(`${at}.`) || path.startsWith(`${at}[`)

export function nodeForIssue(model: DiagramModel, issuePath: string): string | null {
  let found: { id: string; at: string } | null = null
  for (const [id, meta] of model.info) {
    const at = meta.validatorPath
    if (at === undefined || !inside(issuePath, at)) continue
    if (found && at.length < found.at.length) continue
    found = { id, at }
  }
  return found?.id ?? null
}
