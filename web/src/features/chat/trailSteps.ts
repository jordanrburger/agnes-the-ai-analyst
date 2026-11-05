import type { JsonValue } from '../../api/chatFrames'
import type { SourceClaim, ToolPart } from './model'
import { maskSecretText } from './secretMask'
import { unwrapped } from './toolText'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

export interface SearchHit {
  filename: string
}

export type QueryStep = {
  kind: 'query'
  sql: string
  tables: string[]
  filters: string
  rows: number | null
  truncated: boolean
  failed: boolean
}

type StepBody =
  | QueryStep
  | { kind: 'metric'; id: string; name: string; failed: boolean }
  | { kind: 'glossary'; id: string; failed: boolean }
  | { kind: 'glossary-search'; query: string; failed: boolean }
  | { kind: 'search'; query: string; hits: SearchHit[]; failed: boolean }
  | { kind: 'document'; fileId: string; filename: string; failed: boolean }
  | { kind: 'table'; id: string; sampled: boolean; failed: boolean }

export type TrailStep = StepBody & { pending: boolean }

type JsonRecord = Record<string, JsonValue>

const ENVELOPE_PREFIX = /^mcp__.+?__/
const SQL_STOP_WORDS = new Set(['select', 'lateral', 'unnest', 'values', 'only'])
const WHERE_END =
  /\b(group\s+by|order\s+by|limit|having|qualify|window|union|intersect|except|offset)\b/i
const MAX_FILTER_CHARS = 240
const MAX_DOCUMENTS_PER_SEARCH = 3

const isRecord = (value: JsonValue | undefined): value is JsonRecord =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const bareTool = (tool: string) => tool.replace(ENVELOPE_PREFIX, '')

const bashSql = (command: JsonValue | undefined) => {
  if (typeof command !== 'string') return ''
  const stripped = command.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, '')
  if (/&&|\|\||[;|]/.test(stripped)) return ''
  const hit = /^\s*agnes query\s+(?:"((?:\\.|[^"\\])*)"|'([^']*)')/.exec(command)
  if (!hit) return ''
  return hit[1] !== undefined ? hit[1].replace(/\\(["\\$`])/g, '$1') : (hit[2] ?? '')
}

export const queryStatement = (tool: string, args: JsonRecord) => {
  const bare = bareTool(tool)
  if (bare === 'query') return typeof args.sql === 'string' ? args.sql.trim() : ''
  if (bare === 'Bash') return bashSql(args.command).trim()
  return ''
}

const blank = (text: string) => text.replace(/[^\n]/g, ' ')

const withoutLiteralsAndComments = (sql: string) =>
  sql
    .replace(/--[^\n]*/g, blank)
    .replace(/\/\*[\s\S]*?\*\//g, blank)
    .replace(/'(?:''|[^'])*'/g, (m) => `'${blank(m.slice(2))}'`)
    .replace(
      /\b(?:extract|substring|trim|position|overlay)\s*\([^()]*?\bfrom\b/gi,
      (m) => `${m.slice(0, -4)}    `,
    )
    .replace(/\bdistinct\s+from\b/gi, (m) => `${m.slice(0, -4)}    `)

const cteNames = (sql: string) => {
  const names = new Set<string>()
  const re =
    /(?:\bwith(?:\s+recursive)?|,)\s+("?[A-Za-z_][A-Za-z0-9_]*"?)\s+as\s*(?:not\s+)?(?:materialized\s*)?\(/gi
  for (const hit of sql.matchAll(re)) names.add((hit[1] ?? '').replace(/"/g, '').toLowerCase())
  return names
}

const NAME_PART = '(?:"[^"]+"|`[^`]+`|[A-Za-z_][A-Za-z0-9_$]*)'
const FROM_JOIN = new RegExp(
  `\\b(?:from|join)\\s+(${NAME_PART}(?:\\s*\\.\\s*${NAME_PART})*)(\\s*\\()?`,
  'gi',
)

export const tablesInSql = (sql: string) => {
  if (!sql.trim()) return []
  const clean = withoutLiteralsAndComments(sql)
  const ctes = cteNames(clean)
  const found: string[] = []
  const seen = new Set<string>()
  for (const hit of clean.matchAll(FROM_JOIN)) {
    if (hit[2]) continue
    const segments = (hit[1] ?? '').split(/\s*\.\s*/).map((s) => s.replace(/^["`]|["`]$/g, ''))
    const name = segments[segments.length - 1] ?? ''
    const key = name.toLowerCase()
    if (!name || name.length > 80 || SQL_STOP_WORDS.has(key) || ctes.has(key) || seen.has(key)) {
      continue
    }
    seen.add(key)
    found.push(name)
  }
  return found
}

const topLevelWhere = (clean: string) => {
  for (const hit of clean.matchAll(/\bwhere\b/gi)) {
    let depth = 0
    for (let i = 0; i < hit.index; i += 1) {
      if (clean[i] === '(') depth += 1
      else if (clean[i] === ')') depth -= 1
    }
    if (depth === 0) return hit.index
  }
  return -1
}

export const filtersInSql = (sql: string) => {
  const clean = withoutLiteralsAndComments(sql)
  const at = topLevelWhere(clean)
  if (at === -1) return ''
  const tail = sql.slice(at + 5)
  const cleanTail = clean.slice(at + 5)
  const end = cleanTail.search(WHERE_END)
  let depth = 0
  let cut = end === -1 ? cleanTail.length : end
  for (let i = 0; i < cut; i += 1) {
    if (cleanTail[i] === '(') depth += 1
    else if (cleanTail[i] === ')') {
      depth -= 1
      if (depth < 0) {
        cut = i
        break
      }
    }
  }
  const text = tail.slice(0, cut).replace(/\s+/g, ' ').replace(/;\s*$/, '').trim()
  return text.length > MAX_FILTER_CHARS ? `${text.slice(0, MAX_FILTER_CHARS - 1).trimEnd()}…` : text
}

export const parsedResult = (result: JsonValue | undefined): JsonRecord | null => {
  if (result === undefined) return null
  const value = unwrapped(result)
  return isRecord(value) ? value : null
}

const rowCount = (result: JsonValue | undefined) => {
  const parsed = parsedResult(result)
  if (!parsed) return null
  const truncated = parsed.truncated === true
  if (Array.isArray(parsed.rows)) return { rows: parsed.rows.length, truncated }
  if (typeof parsed.rows === 'number' && Number.isFinite(parsed.rows)) {
    return { rows: parsed.rows, truncated: false }
  }
  if (typeof parsed.row_count === 'number') return { rows: parsed.row_count, truncated }
  return null
}

const searchHits = (result: JsonValue | undefined): SearchHit[] => {
  const list = parsedResult(result)?.results
  const hits: SearchHit[] = []
  const seen = new Set<string>()
  for (const hit of Array.isArray(list) ? list : []) {
    const filename = isRecord(hit) && typeof hit.filename === 'string' ? hit.filename.trim() : ''
    if (!filename || seen.has(filename.toLowerCase())) continue
    seen.add(filename.toLowerCase())
    hits.push({ filename })
  }
  return hits
}

const metricName = (id: string, result: JsonValue | undefined) => {
  const parsed = parsedResult(result)
  const leaf = id.split('/').pop() ?? id
  const named = [parsed?.display_name, parsed?.label, parsed?.name].find(
    (v): v is string => typeof v === 'string' && v.trim() !== '',
  )
  if (named && named.trim() !== leaf) return named.trim()
  const words = leaf.replace(/[_-]+/g, ' ').trim()
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : id
}

const stringArg = (args: JsonRecord, key: string) => {
  const value = args[key]
  return typeof value === 'string' ? value.trim() : ''
}

const stepOf = (part: ToolPart): StepBody | null => {
  const tool = bareTool(part.tool)
  const args = part.args
  const failed = part.state === 'output-error'
  const pending = part.state === 'input-available'
  const sql = queryStatement(part.tool, args)
  if (sql) {
    const counted = failed || pending ? null : rowCount(part.result)
    return {
      kind: 'query',
      sql: maskSecretText(sql),
      tables: tablesInSql(sql),
      filters: maskSecretText(filtersInSql(sql)),
      rows: counted ? counted.rows : null,
      truncated: counted ? counted.truncated : false,
      failed,
    }
  }
  if (tool === 'metric_get') {
    const id = stringArg(args, 'metric_id')
    return id
      ? {
          kind: 'metric',
          id,
          name: metricName(id, failed || pending ? undefined : part.result),
          failed,
        }
      : null
  }
  if (tool === 'glossary_get') {
    const id = stringArg(args, 'term_id')
    return id ? { kind: 'glossary', id, failed } : null
  }
  if (tool === 'glossary_search') {
    const query = stringArg(args, 'query')
    return query ? { kind: 'glossary-search', query, failed } : null
  }
  if (tool === 'collections_search' || tool === 'knowledge_search') {
    const query = stringArg(args, 'query')
    return query
      ? { kind: 'search', query, hits: failed || pending ? [] : searchHits(part.result), failed }
      : null
  }
  if (tool === 'collection_file_read') {
    const fileId = stringArg(args, 'file_id')
    const parsed = failed || pending ? null : parsedResult(part.result)
    const filename = typeof parsed?.filename === 'string' ? parsed.filename : ''
    return fileId ? { kind: 'document', fileId, filename, failed } : null
  }
  if (tool === 'describe' || tool === 'schema' || tool === 'get_schema') {
    const id = stringArg(args, 'table_id') || stringArg(args, 'table')
    return id ? { kind: 'table', id, sampled: tool === 'describe', failed } : null
  }
  return null
}

export const trailSteps = (parts: readonly ToolPart[]) =>
  parts.flatMap((part) => {
    const step = stepOf(part)
    return step ? [{ ...step, pending: part.state === 'input-available' }] : []
  })

const claimKey = (kind: string, ref: string) => {
  const value = ref.trim().toLowerCase()
  if (kind === 'table') return `table:${value.replace(/"/g, '').split('.').pop()}`
  if (kind === 'document') return `document:${value.split('/').pop()}`
  return `${kind}:${value}`
}

export const derivedClaims = (steps: readonly TrailStep[]): SourceClaim[] => {
  const claims: SourceClaim[] = []
  const seen = new Set<string>()
  const add = (kind: string, ref: string) => {
    if (!ref) return
    const key = claimKey(kind, ref)
    if (seen.has(key)) return
    seen.add(key)
    claims.push({ kind, ref, verified: true })
  }
  for (const step of steps) {
    if (step.failed || step.pending) continue
    if (step.kind === 'query') step.tables.forEach((t) => add('table', t))
    else if (step.kind === 'table') add('table', step.id)
    else if (step.kind === 'metric') add('metric', step.id)
    else if (step.kind === 'glossary') add('glossary', step.id)
    else if (step.kind === 'document' && step.filename) add('document', step.filename)
    else if (step.kind === 'search') {
      step.hits.slice(0, MAX_DOCUMENTS_PER_SEARCH).forEach((h) => add('document', h.filename))
    }
  }
  return claims
}

export const mergeClaims = (
  declared: readonly SourceClaim[],
  derived: readonly SourceClaim[],
): SourceClaim[] => {
  const out = [...declared]
  const seen = new Set(
    out.filter((c) => c.kind !== 'assumption').map((c) => claimKey(c.kind, c.ref)),
  )
  for (const claim of derived) {
    const key = claimKey(claim.kind, claim.ref)
    if (seen.has(key)) continue
    seen.add(key)
    out.push(claim)
  }
  return out
}

const rowsWord = (count: number) => pluralWord(count, 'row')

export const rowsLabel = (step: QueryStep) => {
  if (step.failed) return "Didn't run"
  if (step.rows === null) return ''
  const n = formatNumber(step.rows)
  return step.truncated
    ? `First ${n} ${rowsWord(step.rows)} returned`
    : `${n} ${rowsWord(step.rows)} returned`
}

const listOf = (names: readonly string[]) => {
  const last = names[names.length - 1] ?? ''
  if (names.length <= 1) return last
  if (names.length === 2) return `${names[0]} and ${last}`
  return `${names.slice(0, -1).join(', ')} and ${last}`
}

export const stepTitle = (step: TrailStep) => {
  switch (step.kind) {
    case 'query':
      return step.tables.length ? `Queried ${listOf(step.tables)}` : 'Ran a query'
    case 'metric':
      return `Read the ${step.name} definition`
    case 'glossary':
      return `Read the glossary term ${step.id}`
    case 'glossary-search':
      return `Checked the glossary for “${step.query}”`
    case 'search':
      return `Searched documents for “${step.query}”`
    case 'document':
      return `Read ${step.filename || 'a document'}`
    case 'table':
      return step.sampled ? `Looked at sample rows of ${step.id}` : `Read the columns of ${step.id}`
  }
}

export const stepMeta = (step: TrailStep) => {
  if (step.pending) return 'Still running'
  if (step.kind === 'query') return rowsLabel(step)
  if (step.failed) return "Didn't work"
  if (step.kind === 'search') {
    return pluralize(step.hits.length, 'document matched', 'documents matched')
  }
  return ''
}
