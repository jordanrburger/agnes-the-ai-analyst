import { ApiError } from '../../api/errors'

export interface DefinitionIssue {
  code: string
  path: string
  message: string
}

interface Mark {
  line: number
  col: number
  dash: boolean
  key: string | null
}

const KEY =
  /^("([^"\\]|\\.)*"|'([^']|'')*'|[^\s#:{}[\],&*!|>'"%@`-][^:#]*?|-[^\s:#][^:#]*?)\s*:(\s|$)/

function unquote(raw: string): string {
  if (raw.startsWith('"')) {
    try {
      return JSON.parse(raw) as string
    } catch {
      return raw.slice(1, -1)
    }
  }
  if (raw.startsWith("'")) return raw.slice(1, -1).replaceAll("''", "'")
  return raw.trim()
}

function startsBlockScalar(rest: string): boolean {
  return /:\s*[|>][-+0-9]*\s*(#.*)?$/.test(rest)
}

function marksOf(text: string): Mark[] {
  const marks: Mark[] = []
  let blockCol: number | null = null
  text.split('\n').forEach((raw, index) => {
    const line = raw.replace(/\r$/, '')
    const body = line.trimStart()
    if (body === '' || body.startsWith('#')) return
    let col = line.length - body.length
    if (blockCol !== null) {
      if (col > blockCol) return
      blockCol = null
    }
    let rest = body
    while (rest === '-' || rest.startsWith('- ')) {
      marks.push({ line: index + 1, col, dash: true, key: null })
      const after = rest.slice(1)
      const trimmed = after.trimStart()
      col += 1 + after.length - trimmed.length
      rest = trimmed
      if (rest === '') return
    }
    const key = KEY.exec(rest)
    marks.push({ line: index + 1, col, dash: false, key: key ? unquote(key[1]!) : null })
    if (key && startsBlockScalar(rest)) blockCol = col
  })
  return marks
}

export function pathSegments(path: string): (string | number)[] {
  if (path === '' || path === '(root)') return []
  const segments: (string | number)[] = []
  for (const match of path.matchAll(/\[(\d+)\]|([^.[\]]+)/g)) {
    segments.push(match[1] !== undefined ? Number(match[1]) : match[2]!)
  }
  return segments
}

function scopeEnd(marks: Mark[], index: number): number {
  const own = marks[index]!
  for (let next = index + 1; next < marks.length; next += 1) {
    const mark = marks[next]!
    if (mark.line === own.line) continue
    if (mark.col < own.col || (mark.col === own.col && (own.dash || !mark.dash))) return next
  }
  return marks.length
}

export function lineOfPath(text: string, path: string): number | null {
  const marks = marksOf(text)
  let from = 0
  let to = marks.length
  let found: number | null = null
  for (const segment of pathSegments(path)) {
    const region = marks.slice(from, to)
    if (region.length === 0) break
    const col = Math.min(...region.map((mark) => mark.col))
    let seen = 0
    const index =
      typeof segment === 'number'
        ? region.findIndex((mark) => mark.dash && mark.col === col && seen++ === segment)
        : region.findIndex((mark) => !mark.dash && mark.col === col && mark.key === segment)
    if (index < 0) break
    const at = from + index
    found = marks[at]!.line
    from = at + 1
    to = scopeEnd(marks, at)
  }
  return found
}

export function plainMessage(issue: DefinitionIssue): string {
  if (issue.code !== 'schema') return issue.message
  if (issue.path === 'workflow' && issue.message.includes('does not match')) {
    return 'the workflow name uses lowercase letters, digits and hyphens, starts with a letter or digit and has at most 63 characters'
  }
  const missing = /^'([^']+)' is a required property$/.exec(issue.message)
  if (missing) return `${missing[1]} is missing`
  const extra = /^Additional properties are not allowed \((.+) (?:was|were) unexpected\)$/.exec(
    issue.message,
  )
  if (extra) return `${extra[1]} is not allowed here`
  return issue.message
}

export function issueText(text: string, issue: DefinitionIssue): string {
  const line = lineOfPath(text, issue.path)
  const where = issue.path && issue.path !== '(root)' ? issue.path : null
  const message = plainMessage(issue)
  if (line !== null) return `Line ${line}${where ? ` (${where})` : ''}: ${message}`
  return where ? `${where}: ${message}` : message
}

function detailOf(error: unknown): Record<string, unknown> | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  return typeof detail === 'object' && detail !== null && !Array.isArray(detail)
    ? (detail as Record<string, unknown>)
    : null
}

export function unreadableYaml(message: string): string {
  const lines = message.split('\n')
  let at = -1
  lines.forEach((line, index) => {
    if (/^\s*in "<[^>]*>", line \d+, column \d+/.test(line)) at = index
  })
  const mark = at >= 0 ? /line (\d+), column (\d+)/.exec(lines[at]!) : null
  const problem = (at > 0 ? lines[at - 1]! : (lines[0] ?? ''))
    .replace(/^not valid YAML:\s*/, '')
    .trim()
  const hint = 'Check the indentation, colons and quotes there.'
  if (mark) {
    return `Line ${mark[1]}, column ${mark[2]} is not valid YAML${problem ? ` (${problem})` : ''}. ${hint}`
  }
  if (/at most \d+ KB/.test(message)) return `The definition is too long: ${message}.`
  if (/nests too deeply/.test(message)) return 'The definition nests too deeply to be read.'
  return 'The definition is not valid YAML. Check the indentation, colons and quotes.'
}

export function definitionProblems(error: unknown, text: string): string[] | null {
  const detail = detailOf(error)
  if (!detail) return null
  if (detail.error === 'invalid_definition' && Array.isArray(detail.errors)) {
    return (detail.errors as DefinitionIssue[]).map((issue) => issueText(text, issue))
  }
  if (detail.error === 'invalid_content' && typeof detail.message === 'string') {
    return [unreadableYaml(detail.message)]
  }
  return null
}

export function staleBaseHead(error: unknown): number | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = detailOf(error)
  if (detail?.error !== 'base_not_head') return null
  return typeof detail.head_version === 'number' ? detail.head_version : 0
}

export function starterDefinition(goal: string): string {
  const said = goal.trim()
  const short = said !== '' && Array.from(said).length <= 500
  const lines = [
    'workflow: my-workflow',
    `goal: ${JSON.stringify(short ? said : 'Say in one sentence what this workflow achieves')}`,
  ]
  if (said !== '' && !short) lines.push(`description: ${JSON.stringify(said)}`)
  lines.push(
    'trigger: manual',
    'budget: {usd: 1}',
    'bindings:',
    '  writer: {agent: default}',
    'do:',
    '  - draft:',
    '      agent: $bindings.writer',
    '      task: Say what the agent does in this step',
    '      output_schema: {text: string}',
    '      budget: {usd: 0.5}',
    '',
  )
  return lines.join('\n')
}
