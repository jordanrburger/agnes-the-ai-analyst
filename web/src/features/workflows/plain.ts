import { humanize } from './present'

export interface ApprovalText {
  who: string
  verb: string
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
  return {
    who: groups.map((group) => group.join(', or ')).join(' and '),
    verb: groups.length > 1 ? 'approve' : 'approves',
    exact: parts.join(' and '),
  }
}

const REFERENCE = /\$([A-Za-z_][A-Za-z0-9_]*)((?:\.[A-Za-z0-9_-]+|\[\d+\])*)/g

function words(parts: string[]): string {
  return parts.map((part) => humanize(part).toLowerCase()).join(' ')
}

function reference(root: string, rest: string): string {
  const path = rest.split(/\.|\[|\]/).filter(Boolean)
  if (root === 'bindings') return path[0] ? `the ${words(path.slice(0, 1))}` : 'the input'
  if (root === 'rework') {
    const [first, second] = path
    if (first === 'iteration') return 'the round number'
    if (first === 'feedback' && second === 'payload') return 'the rejected draft'
    if (first === 'feedback' && second === 'step') return 'the rejected step'
    return "the reviewer's feedback"
  }
  if (root === 'run') {
    if (path[0] === 'previous_success') return 'the previous successful run'
    if (path[0] === 'input')
      return path.length > 1 ? `${words(path.slice(1))} from the input` : 'the input'
    return 'the run'
  }
  const field = path[0] === 'output' ? path.slice(1) : path
  const step = humanize(root)
  return field.length > 0 ? `${words(field)} from ${step}` : `the result of ${step}`
}

export function describeReferences(text: string): string {
  return text.replace(REFERENCE, (_all, root: string, rest: string) => reference(root, rest))
}
