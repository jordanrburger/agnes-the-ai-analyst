import { humanize, isObj, items, list, stepLabel, str, type Obj } from '../present'
import type { ContractView, Definition, EditOp } from '../types'

export type Titles = ReadonlyMap<string, string>

function childLists(body: Obj): unknown[] {
  const lists: unknown[] = []
  if (Array.isArray(body.do)) lists.push(body.do)
  for (const entry of list(body.switch)) {
    if (!isObj(entry)) continue
    if (Array.isArray(entry.do)) lists.push(entry.do)
    if (Array.isArray(entry.default)) lists.push(entry.default)
  }
  if (isObj(body.for)) lists.push(body.for.do)
  if (isObj(body.rework)) lists.push(body.rework.do)
  return lists
}

export function stepsOf(definition: Definition | null | undefined): Map<string, Obj> {
  const out = new Map<string, Obj>()
  const visit = (name: string, body: Obj) => {
    if (!out.has(name)) out.set(name, body)
    for (const steps of childLists(body))
      for (const [child, inner] of items(steps)) visit(child, inner)
    if (isObj(body.fork))
      for (const [branch, inner] of Object.entries(body.fork))
        if (isObj(inner)) visit(branch, inner)
  }
  for (const [name, body] of items(definition?.do)) visit(name, body)
  return out
}

export function stepTitles(definition: Definition | null | undefined): Map<string, string> {
  const out = new Map<string, string>()
  for (const [name, body] of stepsOf(definition)) out.set(name, stepLabel(name, body))
  return out
}

export function titleOf(titles: Titles, name: string): string {
  return titles.get(name) ?? humanize(name)
}

const WORKFLOW_FIELDS: Record<string, string> = {
  goal: 'the goal',
  description: 'the description',
  trigger: 'how it starts',
  budget: 'the budget',
  watch: 'the failure limit',
}

export function opText(op: EditOp, titles: Titles): string {
  const step = (name: string) => `“${titleOf(titles, name)}”`
  switch (op.op) {
    case 'set': {
      if (op.step) return `Your change to ${step(op.step)}`
      const head = op.field.split('.')[0] ?? op.field
      return `Your change to ${WORKFLOW_FIELDS[head] ?? humanize(op.field).toLowerCase()}`
    }
    case 'set_binding':
      return `Your change to the binding ${humanize(op.name)}`
    case 'remove_binding':
      return `Removing the binding ${humanize(op.name)}`
    case 'insert':
      return op.title ? `Adding the step “${op.title}”` : 'Adding a step'
    case 'move':
      return `Moving ${step(op.step)}`
    case 'delete':
      return `Deleting ${step(op.step)}`
    case 'add_case':
      return `Adding a case to ${step(op.step)}`
    case 'remove_case':
      return `Removing case ${op.index + 1} of ${step(op.step)}`
    case 'add_branch':
      return `Adding the branch “${humanize(op.branch)}” to ${step(op.step)}`
    case 'remove_branch':
      return `Removing the branch ${step(op.branch)} from ${step(op.step)}`
  }
}

function sentence(text: string): string {
  const trimmed = text.trim()
  if (trimmed === '') return 'It could not be applied.'
  const head = trimmed.charAt(0).toUpperCase() + trimmed.slice(1)
  return /[.!?]$/.test(head) ? head : `${head}.`
}

const REASONS: [RegExp, (match: RegExpExecArray, titles: Titles) => string][] = [
  [/^there is no step named (\S+)$/, (m, t) => `The step “${titleOf(t, m[1]!)}” was removed.`],
  [
    /^the step (\S+) is not in that list$/,
    (m, t) => `“${titleOf(t, m[1]!)}” moved somewhere else.`,
  ],
  [
    /^the decision (\S+) has no case (\d+)$/,
    (m, t) => `“${titleOf(t, m[1]!)}” no longer has case ${Number(m[2]) + 1}.`,
  ],
  [/^the name (\S+) is taken$/, (m) => `Another step or branch is already named ${m[1]}.`],
  [/^there is no binding named (\S+)$/, (m) => `The binding ${humanize(m[1]!)} was removed.`],
]

export function reasonText(reason: string | null | undefined, titles: Titles): string {
  const text = (reason ?? '').trim()
  for (const [pattern, say] of REASONS) {
    const match = pattern.exec(text)
    if (match) return say(match, titles)
  }
  return sentence(text)
}

export function mergeable(last: EditOp | undefined, next: EditOp): boolean {
  if (!last) return false
  if (last.op === 'set' && next.op === 'set')
    return (last.step ?? null) === (next.step ?? null) && last.field === next.field
  if (last.op === 'set_binding' && next.op === 'set_binding') return last.name === next.name
  return false
}

export function contractMap(entries: readonly unknown[] | undefined): Map<string, ContractView> {
  const out = new Map<string, ContractView>()
  for (const entry of entries ?? []) {
    if (!isObj(entry) || typeof entry.name !== 'string' || !Array.isArray(entry.inputs)) continue
    out.set(entry.name, {
      ...(entry as unknown as ContractView),
      destinations: Array.isArray(entry.destinations)
        ? (entry.destinations as ContractView['destinations'])
        : [],
    })
  }
  return out
}

const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/

function destinationNames(contract: ContractView): Set<string> {
  return new Set(contract.destinations.map((entry) => entry.path.replace(/\[\]$/, '')))
}

export function destinationChanged(
  ops: readonly EditOp[],
  definition: Definition | null | undefined,
  contracts: ReadonlyMap<string, ContractView>,
): boolean {
  const steps = stepsOf(definition)
  const contractOf = (body: Obj | undefined) =>
    body ? contracts.get(str(body.call) || str(body.action)) : undefined
  const bound = new Set<string>()
  for (const body of steps.values()) {
    const contract = contractOf(body)
    if (!contract || !isObj(body.input)) continue
    for (const name of destinationNames(contract)) {
      const value = body.input[name]
      for (const item of Array.isArray(value) ? value : [value]) {
        const match = typeof item === 'string' ? BINDING_REF.exec(item) : null
        if (match) bound.add(match[1]!)
      }
    }
  }
  return ops.some((op) => {
    if (op.op === 'set_binding' || op.op === 'remove_binding') return bound.has(op.name)
    if (op.op !== 'set' || !op.step) return false
    if (op.field === 'call' || op.field === 'action') return true
    if (!op.field.startsWith('input.')) return false
    const contract = contractOf(steps.get(op.step))
    const name = op.field.slice('input.'.length).split('.')[0] ?? ''
    return contract !== undefined && destinationNames(contract).has(name)
  })
}
