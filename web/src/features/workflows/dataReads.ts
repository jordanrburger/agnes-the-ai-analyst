import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { humanize, isObj, list, str } from './present'

export type DataReadKind = 'query' | 'search' | 'read'
export type DataReadOutcome = 'ok' | 'refused' | 'failed'

export interface DataRead {
  kind: DataReadKind
  sql: string | null
  collection: string | null
  query: string | null
  file: string | null
  sources: string[]
  rows: number
  truncated: boolean
  outcome: DataReadOutcome
  error: string | null
}

export interface DataLimits {
  queries: number
  rows: number
  queriesUsed: number
  rowsUsed: number
}

const KINDS: ReadonlySet<string> = new Set(['query', 'search', 'read'])
const OUTCOMES: ReadonlySet<string> = new Set(['ok', 'refused', 'failed'])
const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/

function count(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null
}

function text(value: unknown): string | null {
  const shown = str(value).trim()
  return shown === '' ? null : shown
}

export function dataReadsOf(value: unknown): DataRead[] {
  return list(value).flatMap((entry): DataRead[] => {
    if (!isObj(entry)) return []
    const kind = str(entry.kind)
    if (!KINDS.has(kind)) return []
    const outcome = str(entry.outcome)
    return [
      {
        kind: kind as DataReadKind,
        sql: text(entry.sql),
        collection: text(entry.collection),
        query: text(entry.query),
        file: text(entry.file),
        sources: list(entry.sources).filter(
          (source): source is string => typeof source === 'string' && source !== '',
        ),
        rows: count(entry.rows) ?? 0,
        truncated: entry.truncated === true,
        outcome: OUTCOMES.has(outcome) ? (outcome as DataReadOutcome) : 'ok',
        error: text(entry.error),
      },
    ]
  })
}

export function dataLimitsOf(value: unknown): DataLimits | null {
  if (!isObj(value)) return null
  const queries = count(value.queries)
  const rows = count(value.rows)
  const queriesUsed = count(value.queries_used)
  const rowsUsed = count(value.rows_used)
  if (queries === null || rows === null || queriesUsed === null || rowsUsed === null) return null
  return { queries, rows, queriesUsed, rowsUsed }
}

export function limitsLine(limits: DataLimits): string {
  return [
    `${formatNumber(limits.queriesUsed)} of ${pluralize(limits.queries, 'query', 'queries')}`,
    `${formatNumber(limits.rowsUsed)} of ${pluralize(limits.rows, 'row')}`,
  ].join(' · ')
}

export function collectionNames(definition: unknown): Map<string, string> {
  const out = new Map<string, string>()
  const bindings = isObj(definition) && isObj(definition.bindings) ? definition.bindings : {}
  for (const [name, entry] of Object.entries(bindings)) {
    const id = isObj(entry) ? str(entry.collection) : ''
    if (id && !out.has(id)) out.set(id, humanize(name))
  }
  return out
}

export function collectionLabel(value: string, names: ReadonlyMap<string, string>): string {
  const bound = BINDING_REF.exec(value)?.[1]
  if (bound) return humanize(bound)
  return names.get(value) ?? value
}

export function sourceLabel(source: string, names: ReadonlyMap<string, string>): string {
  const at = source.indexOf(':')
  if (at < 0) return source
  const kind = source.slice(0, at)
  const value = source.slice(at + 1)
  return kind === 'collection' ? collectionLabel(value, names) : value
}

export function readHeadline(read: DataRead, names: ReadonlyMap<string, string>): string {
  const where = read.collection ? collectionLabel(read.collection, names) : 'a collection'
  if (read.kind === 'search')
    return read.query ? `Searched ${where} for “${read.query}”` : `Searched ${where}`
  if (read.kind === 'read')
    return read.file ? `Read ${read.file} from ${where}` : `Read a file from ${where}`
  const sources = [...new Set(read.sources.map((source) => sourceLabel(source, names)))]
  if (sources.length > 0) return `Queried ${sources.join(', ')}`
  return read.outcome === 'ok' ? 'Queried the data' : 'Query'
}

export function readAmount(read: DataRead): string | null {
  if (read.outcome !== 'ok') return null
  if (read.kind === 'read' && read.rows === 0) return null
  const amount =
    read.kind === 'search' ? pluralize(read.rows, 'result') : pluralize(read.rows, 'row')
  return read.truncated ? `${amount}, cut short at the limit` : amount
}

const WHAT: Record<DataReadKind, string> = {
  query: 'The query',
  search: 'The search',
  read: 'Reading the file',
}

function sentence(value: string): string {
  const head = value.charAt(0).toUpperCase() + value.slice(1)
  return /[.!?]$/.test(head) ? head : `${head}.`
}

export function readProblem(read: DataRead): string | null {
  if (read.outcome === 'ok') return null
  if (read.error) return sentence(read.error)
  return read.outcome === 'refused'
    ? `${WHAT[read.kind]} was refused.`
    : `${WHAT[read.kind]} failed.`
}
