import { describeCondition } from './conditions'
import { describeApproval, describeReferences, loopScope } from './plain'
import { clockScheduleWords, zoneLabel } from './schedule'
import type { Fact } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { sentenceWord, type StatusTone } from '../../patterns/statusWords'
import type {
  Definition,
  FieldOrigin,
  OriginSource,
  StepBody,
  WorkflowCheck,
  WorkflowConsent,
  WorkflowStateKind,
  Viewer,
} from './types'
import { pluralWord } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

export type Obj = Record<string, unknown>

export const APP_JOB = 'app.run_job'

const NO_APP_NAMES: ReadonlyMap<string, string> = new Map()

export const isObj = (value: unknown): value is Obj =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
export const str = (value: unknown): string => (typeof value === 'string' ? value : '')
export const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])

export const DEPUTY_RESUMABLE = ['owner_request', 'failure_threshold'] as const
export const MAX_DEPUTY_DAYS = 366

const PAUSE_WORDS: Record<string, string> = {
  trashed: 'it was moved to the bin',
  ownership_transfer: 'it was handed to a new owner',
  owner_left: 'its owner left',
  consent_revoked: 'a consent it relies on was withdrawn',
  failure_threshold:
    'its runs kept failing, or one failed for a reason that will not go away on its own',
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

export function listState(row: {
  active_version?: number | null
  paused_reason?: string | null
  paused?: { reason: string } | null
  agent_stopped?: boolean
}): WorkflowState {
  const state = workflowState(row)
  if (state.kind === 'active' && row.agent_stopped)
    return { kind: 'active', tone: 'needs-you', label: 'Stopped by an edit' }
  return state
}

const PRODUCT_NAMES: Record<string, string> = {
  linear: 'Linear',
  slack: 'Slack',
  jira: 'Jira',
  gmail: 'Gmail',
}

export function humanize(name: string): string {
  const words = name.replace(/[-_]+/g, ' ').split(' ')
  return sentenceWord(words.map((word) => PRODUCT_NAMES[word.toLowerCase()] ?? word).join(' '))
}

const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']

function inRange(value: string, low: number, high: number): number | null {
  if (!/^\d{1,2}$/.test(value)) return null
  const number = Number(value)
  return number >= low && number <= high ? number : null
}

function clock(hour: number, minute: number, zone: string): string {
  return `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')} ${zone}`
}

const INTERVAL = /^every (\d+)([mh])$/
const AFTER = /^after (\d+)([mh])$/
const CRON = /^cron ((?:\S+\s+){4}\S+)$/
const MIN_INTERVAL_MINUTES = 15
const MAX_INTERVAL_MINUTES = 366 * 24 * 60
const COUNTED = ' (counted from activation)'

function everyMinutes(field: string): string | null {
  if (!/^\d{1,2}(,\d{1,2})+$/.test(field)) return null
  const minutes = field.split(',').map(Number)
  const every = (minutes[1] ?? 0) - (minutes[0] ?? 0)
  const first = minutes[0] ?? 0
  const even = minutes.every((minute, index) => minute === first + index * every)
  if (every <= 0 || !even || first >= every || minutes.length * every !== 60) return null
  return first === 0 ? `every ${every} minutes` : `every ${every} minutes from minute ${first}`
}

function cronText(expression: string, zone: string): string | null {
  const fields = expression.trim().split(/\s+/)
  if (fields.length !== 5) return null
  const [minuteField, hourField, dayField, monthField, weekdayField] = fields as [
    string,
    string,
    string,
    string,
    string,
  ]
  if (monthField !== '*') return null
  const spread = everyMinutes(minuteField)
  if (spread && hourField === '*' && dayField === '*' && weekdayField === '*') return spread
  const hours = /^\*\/(\d{1,2})$/.exec(hourField)
  const atMinute = inRange(minuteField, 0, 59)
  if (hours && atMinute !== null && dayField === '*' && weekdayField === '*') {
    const every = Number(hours[1])
    if (every <= 1 || every > 23 || 24 % every !== 0) return null
    return atMinute === 0 ? `every ${every} hours` : `every ${every} hours at minute ${atMinute}`
  }
  const step = /^\*\/(\d{1,2})$/.exec(minuteField)
  if (step && hourField === '*' && dayField === '*' && weekdayField === '*') {
    const every = Number(step[1])
    if (every <= 0 || every > 60 || 60 % every !== 0) return null
    if (every === 60) return 'every hour'
    return every === 1 ? 'every minute' : `every ${every} minutes`
  }
  const minute = inRange(minuteField, 0, 59)
  if (minute === null) return null
  if (hourField === '*' && dayField === '*' && weekdayField === '*')
    return `every hour at minute ${minute}`
  const hour = inRange(hourField, 0, 23)
  if (hour === null) return null
  const at = clock(hour, minute, zone)
  if (dayField === '*' && weekdayField === '*') return `every day at ${at}`
  if (dayField === '*' && weekdayField === '1-5') return `every weekday (Mon-Fri) at ${at}`
  if (dayField === '*') {
    const weekday = inRange(weekdayField, 0, 6)
    return weekday === null ? null : `every ${WEEKDAYS[weekday]} at ${at}`
  }
  if (weekdayField === '*') {
    const day = inRange(dayField, 1, 28)
    return day === null ? null : `on day ${day} of every month at ${at}`
  }
  return null
}

export function scheduleText(schedule: string, timezone = ''): string {
  const text = schedule.trim()
  const words = clockScheduleWords(text, timezone)
  if (words) return words
  const every = INTERVAL.exec(text)
  if (every) {
    const minutes = Number(every[1]) * (every[2] === 'h' ? 60 : 1)
    if (minutes < MIN_INTERVAL_MINUTES || minutes > MAX_INTERVAL_MINUTES) return text
    const count = Number(every[1])
    if (every[2] === 'm') return `every ${count} minutes${COUNTED}`
    if (count === 1) return `every hour${COUNTED}`
    if (count === 24) return `every day${COUNTED}`
    if (count === 168) return `every week${COUNTED}`
    return `every ${count} hours${COUNTED}`
  }
  const after = AFTER.exec(text)
  if (after) {
    const count = Number(after[1])
    return `${pluralize(count, after[2] === 'h' ? 'hour' : 'minute')} after the previous run finished`
  }
  const cron = CRON.exec(text)
  if (cron) {
    const expression = cron[1]!
    return (
      cronText(expression, zoneLabel(timezone)) ??
      `on the schedule ${expression} (${zoneLabel(timezone)})`
    )
  }
  return text
}

export function triggerText(definition: Definition | null | undefined): string {
  const trigger = definition?.trigger
  if (!isObj(trigger)) return 'Starts when someone runs it'
  if (typeof trigger.schedule === 'string') {
    const zone = typeof trigger.timezone === 'string' ? trigger.timezone : ''
    return `Runs ${scheduleText(trigger.schedule, zone)}`
  }
  if (trigger.webhook === true) return 'Starts when its webhook is called'
  if (isObj(trigger.form)) return 'Starts when someone fills in its form'
  if (isObj(trigger.event) && typeof trigger.event.project === 'string')
    return `Starts when a Jira issue is created in ${trigger.event.project}`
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

export function resolve(definition: Definition, value: unknown): string {
  const text = str(value)
  return text.startsWith('$bindings.') ? bindingValue(definition, text) : text
}

export const RUN_STARTER = '$run.starter'

export function answeredBy(definition: Definition, body: Obj): string {
  if (str(body.human) === RUN_STARTER) return 'whoever started the run'
  const who = resolve(definition, body.human)
  const unresolved = /^\$bindings\.([a-z][a-z0-9_]*)$/.exec(who)
  return unresolved ? `the ${unresolved[1]!.replace(/_/g, ' ')}` : who
}

function whoAnswers(definition: Definition, body: Obj): string {
  const brand = currentBrand().full
  if (str(body.human) !== RUN_STARTER)
    return `${resolve(definition, body.human)}, as an ${brand} user`
  const fallback = body.fallback === undefined ? 'the owner' : resolve(definition, body.fallback)
  return `Whoever started the run, as an ${brand} user; a run nobody started goes to ${fallback}`
}

export function clip(text: string, max: number): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > max ? `${flat.slice(0, max - 1).trimEnd()}…` : flat
}

function approvalText(value: unknown): string {
  const said = describeApproval(value)
  return said ? `approved by ${said.who}` : 'no approval needed'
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

export interface StepDetail {
  label: string
  text: string
  lines?: string[]
  code?: boolean
  collection?: string
  artifact?: string
}

export interface StepSummary {
  path: string
  name: string
  call: string
  kind: StepKind
  text: string
  line: string
  exact: string
  details: StepDetail[]
}

export function stepKind(body: Obj): StepKind {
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

export interface StepWords {
  appNames?: ReadonlyMap<string, string>
  actionTitles?: ReadonlyMap<string, string>
}

export function appJobSentence(
  input: unknown,
  appNames: ReadonlyMap<string, string> = NO_APP_NAMES,
): string {
  const values = isObj(input) ? input : {}
  const job = str(values.job)
  const app = str(values.app)
  if (!job || !app) return 'Runs a job of an app'
  return `Runs ${job} of ${appNames.get(app) ?? app}`
}

function describe(
  definition: Definition,
  kind: StepKind,
  body: Obj,
  loops: ReadonlySet<string>,
  words: StepWords,
): string {
  switch (kind) {
    case 'agent': {
      const task = describeReferences(str(body.task), loops, titlesOf(definition))
        .replace(/\s+/g, ' ')
        .trim()
      const who = resolve(definition, body.agent)
      return task ? `Agent ${who} works on: ${task}` : `Agent ${who} works on this step`
    }
    case 'call': {
      const call = str(body.call) || str(body.action)
      const input = isObj(body.input) ? body.input : {}
      if (call === APP_JOB)
        return `${appJobSentence(input, words.appNames)}, ${approvalText(body.approval)}`
      if (call === 'agnes.query')
        return `Runs a read-only data query, ${approvalText(body.approval)}`
      if (call === 'tool.read' || call === 'tool.write') {
        const tool = str(input.tool)
        const where = resolve(definition, input.connection)
        const verb = call === 'tool.read' ? 'Reads with' : 'Changes something with'
        return `${verb} tool ${tool} of connection ${where}, ${approvalText(body.approval)}`
      }
      if (call === 'agnes.recipients') {
        const most =
          typeof input.max === 'number'
            ? ` (at most ${pluralize(input.max, 'person', 'people')} a run)`
            : ''
        return `Finds the people to contact with a fixed query${most}; the list is approved once per run, ${approvalText(body.approval)}`
      }
      if (call === 'agnes.search_collection') {
        const query = clip(describeReferences(str(input.query), loops, titlesOf(definition)), 80)
        const top = typeof input.top_k === 'number' ? `, top ${input.top_k}` : ''
        return `Searches a document collection${query ? ` for "${query}"` : ''}${top}, ${approvalText(body.approval)}`
      }
      if (call === 'web.fetch') {
        const pages = list(input.urls).length
        return `Reads ${pages} public web ${pluralWord(pages, 'page')}, ${approvalText(body.approval)}`
      }
      const titled = words.actionTitles?.get(call)
      return `${titled ?? `Calls ${call}`}, ${approvalText(body.approval)}`
    }
    case 'human':
      return `Asks ${answeredBy(definition, body)} a question and waits for the answer`
    case 'workflow':
      return `Runs the workflow ${str(body.workflow)}`
    case 'dedupe':
      return `Skips repeats of the same ${clip(str(body.by).replace(/^\$/, ''), 60)}`
    case 'switch':
      return 'Follows the first case below whose condition is met'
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
      return `Repeats up to ${typeof block.max_repeats === 'number' ? block.max_repeats : '?'} times when rejected, passing on the reviewer's feedback`
    }
    default:
      return 'Runs its steps in order'
  }
}

export function stepLabel(name: string, body: Record<string, unknown> | StepBody): string {
  const title = typeof body.title === 'string' ? body.title.trim() : ''
  return title || humanize(name)
}

export type StepTitles = ReadonlyMap<string, string>

export function stepTitles(
  definition: Definition | null | undefined,
  appNames?: ReadonlyMap<string, string>,
): StepTitles {
  const out = new Map<string, string>()
  if (!definition) return out
  const visit = (entries: [string, Obj][]) => {
    for (const [name, body] of entries) {
      const title = stepLabel(name, body)
      if (title !== humanize(name)) {
        if (!out.has(name)) out.set(name, title)
      } else if ((body.call ?? body.action) === APP_JOB && !out.has(name)) {
        const sentence = appJobSentence(body.input, appNames)
        if (sentence !== 'Runs a job of an app') out.set(name, sentence)
      }
      for (const [, nested] of children(body)) visit(nested)
    }
  }
  visit(items(definition.do))
  return out
}

export function allStepNames(definition: Definition | null | undefined): string[] {
  const out = new Set<string>()
  if (!definition) return []
  const visit = (entries: [string, Obj][]) => {
    for (const [name, body] of entries) {
      out.add(name)
      for (const [, nested] of children(body)) visit(nested)
    }
  }
  visit(items(definition.do))
  return [...out]
}

export function tookOtherwise(
  definition: Definition | null | undefined,
  steps: readonly { step_path: string; state: string; decision?: Record<string, unknown> | null }[],
): boolean {
  if (!definition) return false
  const switches = new Map<string, unknown[]>()
  const visit = (entries: [string, Obj][]) => {
    for (const [name, body] of entries) {
      if (Array.isArray(body.switch)) switches.set(name, body.switch)
      for (const [, nested] of children(body)) visit(nested)
    }
  }
  visit(items(definition.do))
  return steps.some((step) => {
    const picked = step.state === 'succeeded' ? step.decision?.case : undefined
    const cases = switches.get(step.step_path)
    const entry = typeof picked === 'number' && cases ? cases[picked] : undefined
    return isObj(entry) && 'default' in entry
  })
}

const TITLE_CACHE = new WeakMap<object, StepTitles>()

export function titlesOf(definition: Definition): StepTitles {
  let found = TITLE_CACHE.get(definition)
  if (!found) {
    found = stepTitles(definition)
    TITLE_CACHE.set(definition, found)
  }
  return found
}

function stepNames(steps: unknown): string {
  const names = items(steps).map(([name, body]) => stepLabel(name, body))
  return names.length > 0 ? names.join(', then ') : 'nothing'
}

const TYPE_WORDS: Record<string, string> = {
  int: 'whole number',
  integer: 'whole number',
  number: 'number',
  bool: 'true or false',
  boolean: 'true or false',
  any: 'anything',
  string: 'text',
}

const MAX_SHAPE_DEPTH = 6

function isTypeToken(value: unknown): boolean {
  return typeof value === 'string' && Object.hasOwn(TYPE_WORDS, value)
}

function shapeText(spec: unknown, depth: number): string {
  if (depth > MAX_SHAPE_DEPTH) return '…'
  if (typeof spec === 'string')
    return Object.hasOwn(TYPE_WORDS, spec.trim()) ? TYPE_WORDS[spec.trim()]! : spec
  if (Array.isArray(spec)) {
    const [first] = spec
    if (spec.length === 1 && (isObj(first) || Array.isArray(first) || isTypeToken(first)))
      return `list of ${shapeText(first, depth + 1)}`
    return spec.map(String).join(' or ')
  }
  if (isObj(spec)) return `{${fieldsText(spec, depth + 1, ', ')}}`
  return ''
}

function fieldsText(schema: Obj, depth: number, separator: string): string {
  const fields = Object.entries(schema).map(([key, type]) => {
    const optional = key.endsWith('?')
    const name = optional ? key.slice(0, -1) : key
    const plainText = type === 'string' && depth === 0
    const shape = plainText ? '' : shapeText(type, depth)
    const head = `${name}${optional ? ' (optional)' : ''}`
    return { optional, text: shape && shape !== 'text' ? `${head}: ${shape}` : head }
  })
  return [...fields.filter((f) => !f.optional), ...fields.filter((f) => f.optional)]
    .map((f) => f.text)
    .join(separator)
}

export function answerFields(schema: unknown): string {
  return isObj(schema) ? fieldsText(schema, 0, '; ') : ''
}

function valueText(definition: Definition, value: unknown, loops: ReadonlySet<string>): string {
  if (typeof value === 'string')
    return describeReferences(resolve(definition, value), loops, titlesOf(definition))
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  if (Array.isArray(value))
    return value.map((item) => valueText(definition, item, loops)).join(', ')
  if (isObj(value))
    return Object.entries(value)
      .map(([key, item]) => `${humanize(key).toLowerCase()} ${valueText(definition, item, loops)}`)
      .join(', ')
  return ''
}

function inputText(definition: Definition, input: Obj, loops: ReadonlySet<string>): string {
  const parts: string[] = []
  for (const [key, value] of Object.entries(input)) {
    const text = valueText(definition, value, loops)
    if (text) parts.push(`${humanize(key).toLowerCase()}: ${clip(text, 60)}`)
  }
  return parts.join('; ')
}

function escalationText(definition: Definition, body: Obj): string | null {
  const escalate = body.escalate
  if (body.answer === 'none' || !isObj(escalate) || typeof escalate.after_hours !== 'number')
    return null
  const to = str(escalate.to)
  const who = to === 'manager' ? 'the manager of whoever was asked' : resolve(definition, to) || to
  const after = `After ${pluralize(escalate.after_hours, 'hour')} without an answer`
  return escalate.mode === 'hand_over'
    ? `${after} it goes to ${who}, and only they can answer then`
    : `${after} it also goes to ${who}; the first answer counts`
}

function details(
  definition: Definition,
  kind: StepKind,
  body: Obj,
  loops: ReadonlySet<string>,
): StepDetail[] {
  const out: StepDetail[] = []
  if (kind === 'human') {
    const task = describeReferences(str(body.task), loops, titlesOf(definition)).trim()
    if (task) out.push({ label: 'Asks', text: task })
    out.push({ label: 'Who answers', text: whoAnswers(definition, body) })
    out.push({
      label: 'Where',
      text: `In their ${currentBrand().full} Inbox under Needs you, not by email`,
    })
    const fields = answerFields(body.output_schema)
    if (fields) out.push({ label: 'Answer', text: fields })
    const escalates = escalationText(definition, body)
    if (escalates) out.push({ label: 'Escalates', text: escalates })
  } else if (kind === 'call') {
    const call = str(body.call) || str(body.action)
    const input = isObj(body.input) ? body.input : {}
    if (call === 'agnes.query') {
      const sql = str(input.sql).trim()
      if (sql) out.push({ label: 'Query', text: sql, code: true })
    } else if (call === 'tool.read' || call === 'tool.write') {
      out.push({ label: 'Tool', text: str(input.tool) })
      out.push({ label: 'Connection', text: resolve(definition, input.connection) })
      if (isObj(input.arguments))
        out.push({ label: 'Arguments', text: JSON.stringify(input.arguments, null, 2), code: true })
    } else if (call === 'agnes.recipients') {
      const sql = str(input.sql).trim()
      if (sql) out.push({ label: 'Query', text: sql, code: true })
      const columns = (['key', 'email', 'phone', 'name'] as const)
        .filter((field) => str(input[field]))
        .map((field) => `${field} ${str(input[field])}`)
      if (columns.length > 0) out.push({ label: 'Columns', text: columns.join(', ') })
    } else if (call === 'agnes.search_collection') {
      const collection = resolve(definition, input.collection)
      const query = describeReferences(str(input.query), loops, titlesOf(definition))
      if (collection)
        out.push(
          collection.startsWith('$')
            ? {
                label: 'Collection',
                text: describeReferences(collection, loops, titlesOf(definition)),
              }
            : { label: 'Collection', text: collection, collection },
        )
      if (query) out.push({ label: 'Search for', text: query })
      if (typeof input.top_k === 'number')
        out.push({ label: 'Results', text: `The top ${input.top_k} matches` })
    } else if (call === 'web.fetch') {
      const domains = list(input.domains)
        .map((domain) => resolve(definition, domain))
        .filter(Boolean)
      if (domains.length) out.push({ label: 'Domains', text: domains.join(', ') })
      const pages = list(input.urls)
        .map((url) => describeReferences(str(url), loops, titlesOf(definition)))
        .filter(Boolean)
      if (pages.length) out.push({ label: 'Pages', text: pages.join('\n'), lines: pages })
    } else {
      const artifact = resolve(definition, input.artifact)
      const named = artifact && !artifact.startsWith('$') ? artifact : null
      if (named) out.push({ label: 'Artifact', text: named, artifact: named })
      const rest = named
        ? Object.fromEntries(Object.entries(input).filter(([key]) => key !== 'artifact'))
        : input
      const given = inputText(definition, rest, loops)
      if (given) out.push({ label: 'Input', text: given })
    }
  } else if (kind === 'switch') {
    const lines: string[] = []
    let hasDefault = false
    for (const [index, entry] of list(body.switch).entries()) {
      if (!isObj(entry)) continue
      if (Array.isArray(entry.do)) {
        const said =
          typeof entry.when === 'string'
            ? describeCondition(entry.when, loops).text
            : typeof entry.when === 'boolean'
              ? entry.when
                ? 'always'
                : 'never'
              : `option ${index + 1}`
        lines.push(`If ${said} → ${stepNames(entry.do)}`)
      }
      if ('default' in entry) {
        hasDefault = true
        lines.push(
          Array.isArray(entry.default)
            ? `Otherwise → ${stepNames(entry.default)}`
            : 'Otherwise → the run ends',
        )
      }
    }
    if (!hasDefault) lines.push('Otherwise → the run ends')
    out.push({ label: 'Cases', text: lines.join('\n'), lines })
  }
  return out
}

export function items(steps: unknown): [string, Obj][] {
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

export function summarizeSteps(definition: Definition, words: StepWords = {}): StepSummary[] {
  const out: StepSummary[] = []
  const visit = (entries: [string, Obj][], prefix: string, loops: ReadonlySet<string>) => {
    for (const [name, body] of entries) {
      const kind = stepKind(body)
      const label = stepLabel(name, body)
      const path = prefix ? `${prefix} › ${label}` : label
      if (kind !== 'group' || !Array.isArray(body.do)) {
        const exact = [str(body.task), describeApproval(body.approval)?.exact ?? '']
          .filter(Boolean)
          .join(' | ')
        const text = describe(definition, kind, body, loops, words)
        const found = details(definition, kind, body, loops)
        const cases = found.find((detail) => detail.lines)?.lines
        out.push({
          path,
          name,
          call: str(body.call) || str(body.action),
          kind,
          text,
          line: cases
            ? `Chooses the first matching case: ${cases.join('; ')}`
            : kind === 'agent'
              ? clip(text, 160)
              : text,
          exact,
          details: found,
        })
      }
      const inner = isObj(body.for) ? loopScope(loops, body.for) : loops
      for (const [, nested] of children(body)) visit(nested, path, inner)
    }
  }
  visit(items(definition.do), '', new Set())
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
  if (check.status === 'warning') return { tone: 'needs-you', label: 'Warning' }
  return { tone: 'failed', label: 'Problem' }
}

export function checkTitle(check: WorkflowCheck): string {
  return humanize(check.code)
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
  if (consent.revoked_at) return { tone: 'unavailable', label: 'Withdrawn' }
  if (consent.live === false) return { tone: 'unavailable', label: 'Expired' }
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

function pathWords(path: readonly string[] | null | undefined): string {
  return (path ?? []).map((part) => humanize(part).toLowerCase()).join(' › ')
}

function inStep(
  prefix: string,
  step: string,
  path: readonly string[] | null | undefined,
  plain = false,
  titles?: StepTitles,
): string {
  const words = plain ? '' : pathWords((path ?? []).slice(1))
  return `${prefix} ${titles?.get(step) ?? humanize(step)}${words ? ` (${words})` : ''}`
}

export const ORIGINS_LABEL = 'Where the values come from'
export const ORIGINS_UNAVAILABLE = 'Not available. Check what is sent above before approving.'

const addedWords = (by: string | null | undefined): string => {
  const brand = currentBrand().full
  if (by === 'email_sender_binding') return `set by ${brand} from the workflow's email sender`
  if (by === 'connection_binding') return `set by ${brand} from the workflow's connection`
  return `added by ${brand} when it prepared the action`
}

function reworkText(path: readonly string[], plain = false): string {
  const [head, ...rest] = path
  const more = pathWords(rest)
  if (head === 'feedback') {
    const [kind, ...tail] = rest
    if (kind === 'payload') {
      const words = plain ? '' : pathWords(tail)
      return words ? `from the rejected draft (${words})` : 'from the rejected draft'
    }
    if (kind === 'reason') return "from the reviewer's reason"
    if (kind === 'step') return 'the rejected step'
    return 'from the rework feedback'
  }
  if (head === 'iteration' || head === 'round')
    return more ? 'from the rework feedback' : 'the rework round'
  if (head === 'max_repeats') return more ? 'from the rework feedback' : 'the rework repeat limit'
  return 'from the rework feedback'
}

export function originText(source: OriginSource, plain = false, titles?: StepTitles): string {
  const path = source.path ?? []
  switch (source.kind) {
    case 'fixed':
      return 'fixed in the workflow'
    case 'binding':
      return `from the workflow's ${humanize(source.binding ?? '').toLowerCase()} setting`
    case 'step': {
      const step = source.step ?? ''
      if (path[0] !== 'output')
        return `from the state of step ${titles?.get(step) ?? humanize(step)}`
      if (source.producer === 'agent')
        return inStep('written by the agent in step', step, path, plain, titles)
      if (source.producer === 'person')
        return inStep('answered by a person in step', step, path, plain, titles)
      return inStep('from step', step, path, plain, titles)
    }
    case 'run_input':
      return !plain && path.length > 0
        ? `from the run input (${pathWords(path)})`
        : 'from the run input'
    case 'run':
      return !plain && path.length > 0 ? `from the run (${pathWords(path)})` : 'from the run'
    case 'loop':
      if (source.loop === 'iteration') return "the loop's round number"
      return !plain && path.length > 0
        ? `from the current item of the loop (${pathWords(path)})`
        : 'from the current item of the loop'
    case 'rework':
      return reworkText(path, plain)
    case 'added':
      return addedWords(source.by)
    case 'more_fields':
      return 'More fields are not listed'
    default:
      return 'where this comes from is not known'
  }
}

export function fieldOriginFacts(entries: readonly FieldOrigin[]): Fact[] {
  return entries.map((entry) => ({
    label: entry.field ? humanize(entry.field) : 'More',
    value:
      entry.sent === false
        ? 'Not sent: it was left empty'
        : `${entry.sources.map((source) => originText(source)).join('; ')}${entry.truncated ? '; and more' : ''}`,
  }))
}
