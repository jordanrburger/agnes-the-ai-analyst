import type { FlowProblem } from '../../../patterns/flowLayout'
import { pluralize } from '../../../patterns/pluralize'
import { plainMessage } from '../definitionCheck'
import { nodeForIssue, type DiagramModel } from '../diagram'
import { humanize, stepKind, type Obj } from '../present'
import type { EditOp, EditorCatalogue, EditIssue } from '../types'
import { catalogueKind, fieldKeys, isStartKey, valueAt } from './fields'

export interface PlacedIssue {
  id: string
  code: string
  text: string
  node: string | null
  step: string | null
  key: string
  atField: boolean
}

const NONE: readonly string[] = []
const NO_IDS: ReadonlySet<string> = new Set()

const NOT_SET = 'Pick or fill this in: the step cannot run without it.'
const IN_PLAIN_WORDS: Record<string, string> = {
  destination_missing: NOT_SET,
  input_field_missing: NOT_SET,
  agent_output_missing: 'Add at least one output field: an agent step says what it answers with.',
}
const FIELD_OF: Record<string, string> = { agent_output_missing: 'output_schema' }
const NOT_SET_CODES: ReadonlySet<string> = new Set(['destination_missing', 'input_field_missing'])
const NEEDED_INPUT = / needs '([A-Za-z0-9_.-]+)'$/

function fieldOf(issue: EditIssue, own: string): string {
  if (own === '') return FIELD_OF[issue.code] ?? own
  if (issue.code !== 'input_field_missing' || own !== 'input') return own
  const name = NEEDED_INPUT.exec(issue.message)?.[1]
  return name ? `input.${name}` : own
}

const isEmpty = (value: unknown): boolean =>
  value === undefined ||
  value === null ||
  value === '' ||
  (Array.isArray(value) && value.length === 0)

function oncePerField(entries: PlacedIssue[], steps: ReadonlyMap<string, Obj>): PlacedIssue[] {
  const at = (entry: PlacedIssue) => `${entry.step}\n${entry.key}`
  const notSet = new Set(
    entries.filter((entry) => entry.step !== null && NOT_SET_CODES.has(entry.code)).map(at),
  )
  if (notSet.size === 0) return entries
  const said = new Set<string>()
  return entries.filter((entry) => {
    if (entry.step === null || !notSet.has(at(entry))) return true
    const filled = !isEmpty(valueAt(steps.get(entry.step), entry.key))
    if (!NOT_SET_CODES.has(entry.code)) return filled
    const told = entries.some((other) => at(other) === at(entry) && !NOT_SET_CODES.has(other.code))
    if ((filled && told) || said.has(at(entry))) return false
    said.add(at(entry))
    return true
  })
}

export function sentence(text: string): string {
  const trimmed = text.trim()
  if (trimmed === '') return trimmed
  const head = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(head) ? head : `${head}.`
}

const BINDING_KEY = /^bindings\.([a-z][a-z0-9_]*)(?:\.([a-z_]+))?$/
const BINDING_KIND_NOUN: Record<string, string> = {
  agent: 'an agent',
  person: 'a person',
  role: 'a role',
  slack_channel: 'a Slack channel',
  linear_project: 'a Linear project',
  linear_issue: 'a Linear issue',
  jira_project: 'a Jira project',
  email: 'an email address',
  phone: 'a phone number',
  artifact: 'an artifact',
  collection: 'a collection',
  connection: 'a connection',
  web_domain: 'a web domain',
}

export function bindingProblemText(key: string, text: string): string | null {
  const match = BINDING_KEY.exec(key)
  if (!match) return null
  const name = humanize(match[1]!)
  const kind = match[2]
  const noun = kind ? BINDING_KIND_NOUN[kind] : undefined
  const body = /^fill this in\.?$/i.test(text.trim())
    ? noun
      ? `fill in ${noun}.`
      : 'fill in a value.'
    : text.charAt(0).toLowerCase() + text.slice(1)
  return `Used values › ${name}: ${body}`
}

function dotted(path: string): string {
  return path
    .replace(/\[\]/g, '')
    .replace(/\[(\d+)\]/g, '.$1')
    .replace(/^\./, '')
}

export function placeIssues(
  model: DiagramModel,
  issues: readonly EditIssue[],
  steps: ReadonlyMap<string, Obj>,
  catalogue: EditorCatalogue | undefined,
): PlacedIssue[] {
  return oncePerField(placeEach(model, issues, steps, catalogue), steps)
}

function placeEach(
  model: DiagramModel,
  issues: readonly EditIssue[],
  steps: ReadonlyMap<string, Obj>,
  catalogue: EditorCatalogue | undefined,
): PlacedIssue[] {
  return issues.map((issue, index) => {
    const node = nodeForIssue(model, issue.path)
    const meta = node ? model.info.get(node) : undefined
    const step = meta?.stepKey ?? null
    const at = meta?.validatorPath
    const own =
      at !== undefined
        ? dotted(issue.path.slice(at.length))
        : issue.path === '(root)'
          ? ''
          : dotted(issue.path)
    const key = step !== null ? fieldOf(issue, own) : own
    const body = step ? steps.get(step) : undefined
    const kind = step === null ? null : body ? catalogueKind(stepKind(body)) : undefined
    const keys = catalogue && kind !== undefined ? fieldKeys(catalogue, kind) : []
    const plain =
      (step !== null ? IN_PLAIN_WORDS[issue.code] : undefined) ?? sentence(plainMessage(issue))
    return {
      id: `${index}:${issue.code}:${issue.path}`,
      code: issue.code,
      text: (step === null ? bindingProblemText(key, plain) : null) ?? plain,
      node: step === null ? null : node,
      step,
      key,
      atField: key !== '' && keys.some((pattern) => pattern.test(key)),
    }
  })
}

export function problemsAt(
  placed: readonly PlacedIssue[],
  step: string | null,
  key: string,
): readonly string[] {
  const found = placed
    .filter(
      (entry) =>
        entry.step === step &&
        entry.atField &&
        (entry.key === key || entry.key.startsWith(`${key}.`)),
    )
    .map((entry) => entry.text)
  return found.length > 0 ? found : NONE
}

export function notYetTouched(
  placed: readonly PlacedIssue[],
  added: ReadonlySet<string>,
  ops: readonly EditOp[],
): ReadonlySet<string> {
  if (added.size === 0) return NO_IDS
  const set = new Map<string, string[]>()
  for (const op of ops) {
    if (op.op !== 'set' || !op.step) continue
    set.set(op.step, [...(set.get(op.step) ?? []), op.field])
  }
  const held = new Set<string>()
  for (const entry of placed) {
    if (entry.step === null || !added.has(entry.step)) continue
    const key = entry.key
    const touched =
      key !== '' &&
      (set.get(entry.step) ?? []).some(
        (field) => field === key || field.startsWith(`${key}.`) || key.startsWith(`${field}.`),
      )
    if (!touched) held.add(entry.id)
  }
  return held.size > 0 ? held : NO_IDS
}

export function settingsIssue(key: string): boolean {
  return key !== '' && !isStartKey(key)
}

export function problemMarks(
  model: DiagramModel,
  placed: readonly PlacedIssue[],
): Record<string, FlowProblem> {
  const counts = new Map<string, number>()
  const start = model.nodes[0]?.id
  for (const entry of placed) {
    const atStart = entry.step === null && entry.atField && isStartKey(entry.key)
    const node = entry.node ?? (atStart && start ? start : null)
    if (node) counts.set(node, (counts.get(node) ?? 0) + 1)
  }
  return Object.fromEntries(
    [...counts].map(([node, count]) => [node, { count, label: pluralize(count, 'problem') }]),
  )
}
