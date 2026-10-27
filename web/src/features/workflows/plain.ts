import { humanize, isObj } from './present'

export interface ApprovalText {
  who: string
  title: string
  exact: string
}

const ROLE = /^(agent|person)\s*(?:\(\s*\$bindings\.([A-Za-z0-9_]+)\s*\))?$/i

function approver(part: string): string {
  const match = ROLE.exec(part.trim())
  if (!match) return humanize(part.trim().replace(/^\$bindings\./, ''))
  const role = (match[1] as string).toLowerCase()
  const binding = match[2]
  if (!binding) return humanize(role)
  const name = humanize(binding)
  return role === 'agent' && !/agent$/i.test(name) ? `${name} agent` : name
}

export function describeApproval(value: unknown): ApprovalText | null {
  const parts = (Array.isArray(value) ? value : value === undefined ? [] : [value])
    .filter((part): part is string => typeof part === 'string')
    .map((part) => part.trim())
    .filter((part) => part && part !== 'none')
  if (parts.length === 0) return null
  const groups = parts.map((part) => part.split(/\s+or\s+/i).map(approver))
  const who = groups
    .map((group) =>
      group.length > 1
        ? `${group[0]} (or ${group.slice(1).join(' or ')} if it hands it on)`
        : (group[0] as string),
    )
    .join(' and ')
  const escalates = groups.some((group) => group.length > 1)
  const title = escalates
    ? groups
        .map((group) =>
          group.length > 1
            ? `${group[0]} approves, or hands it to ${group.slice(1).join(' or ')}`
            : `${group[0]} approves`,
        )
        .join('; ')
    : `${who} ${groups.length > 1 ? 'approve' : 'approves'}`
  return { who, title, exact: parts.join(' and ') }
}

const REFERENCE = /\$([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_-]+|\[\d+\])*)/g

const RUN_FIELDS: Record<string, string> = {
  id: 'the run id',
  started_at: 'when the run started',
  trigger_kind: 'what started the run',
  previous_success: 'the last successful run',
}

const REWORK_FIELDS: Record<string, string> = {
  max_repeats: 'the repeat limit',
  round: 'the round number',
  iteration: 'the round number',
}

function words(parts: string[]): string {
  return parts.map((part) => humanize(part).toLowerCase()).join(' ')
}

function stepNamesIn(value: unknown, into: Set<string>): Set<string> {
  if (Array.isArray(value)) value.forEach((entry) => stepNamesIn(entry, into))
  else if (isObj(value)) {
    for (const [key, inner] of Object.entries(value)) {
      if ((key === 'do' || key === 'default') && Array.isArray(inner))
        inner.filter(isObj).forEach((entry) => Object.keys(entry).forEach((n) => into.add(n)))
      else if (key === 'fork' && isObj(inner)) Object.keys(inner).forEach((n) => into.add(n))
      stepNamesIn(inner, into)
    }
  }
  return into
}

export function stepNames(definition: unknown): Set<string> {
  return stepNamesIn(definition, new Set())
}

export function loopScope(
  outer: ReadonlySet<string>,
  loop: unknown,
  steps: ReadonlySet<string>,
): Set<string> {
  const inner = new Set(outer)
  const alias = isObj(loop) && typeof loop.as === 'string' ? loop.as : 'item'
  if (!steps.has(alias)) inner.add(alias)
  return inner
}

function reference(root: string, rest: string, loops: ReadonlySet<string>): string {
  const path = rest.split(/\.|\[|\]/).filter(Boolean)
  const [first, second] = path
  if (root === 'bindings') return first ? `the ${words([first])}` : 'the input'
  if (root === 'rework') {
    if (first === 'feedback' && second === 'payload') return 'the rejected draft'
    if (first === 'feedback' && second === 'step') return 'the rejected step'
    if (first === 'feedback') return "the reviewer's feedback"
    if (first && first in REWORK_FIELDS) return REWORK_FIELDS[first] as string
    return first ? `${words(path)} of the rework` : 'the rework'
  }
  if (root === 'run') {
    if (first === 'input') return second ? `input ${words(path.slice(1))}` : 'the run input'
    if (first && first in RUN_FIELDS) return RUN_FIELDS[first] as string
    return first ? `${words(path)} of the run` : 'the run'
  }
  if (loops.has(root)) {
    const name = humanize(root).toLowerCase()
    return path.length > 0 ? `${words(path)} of the current ${name}` : `the current ${name}`
  }
  const field = first === 'output' ? path.slice(1) : path
  const step = humanize(root)
  return field.length > 0 ? `${words(field)} from ${step}` : `the result of ${step}`
}

export function describeReferences(text: string, loops: ReadonlySet<string> = new Set()): string {
  return text.replace(REFERENCE, (_all, root: string, rest: string) => reference(root, rest, loops))
}
