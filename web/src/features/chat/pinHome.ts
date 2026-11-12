import type { JsonValue } from '../../api/chatFrames'
import type { ToolPart } from './model'
import { parsedResult, queryStatement } from './trailSteps'

export interface PinCandidate {
  sql: string
  title: string
}

export type PinToHome = (candidate: PinCandidate) => Promise<{ reused: boolean }>

export const PIN_COPY = {
  label: 'Pin to Home',
  pinned: 'Pinned to Home',
  toast: 'Pinned to Home',
  open: 'Open Home',
  already: 'Already on Home',
} as const

const GENERIC_ALIAS = /^(count|count_star|sum|avg|min|max|total|value|result|n|\?column\?)\W*$/i
const TITLE_MAX = 70

type JsonRecord = Record<string, JsonValue>

const isRecord = (value: JsonValue | undefined): value is JsonRecord =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const finite = (value: JsonValue | undefined): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null

const onlyColumn = (result: JsonRecord | null): JsonValue | undefined => {
  const columns = result?.columns
  return Array.isArray(columns) && columns.length === 1 ? columns[0] : undefined
}

export const singleNumber = (result: JsonRecord | null): number | null => {
  if (!result || !Array.isArray(result.rows) || result.truncated === true) return null
  const column = onlyColumn(result)
  if (column === undefined || result.rows.length !== 1) return null
  const row = result.rows[0]
  if (Array.isArray(row)) return row.length === 1 ? finite(row[0]) : null
  if (!isRecord(row) || typeof column !== 'string') return null
  return finite(row[column])
}

export const tileTitle = (column: JsonValue | undefined, question: string): string => {
  const alias = typeof column === 'string' ? column.trim() : ''
  if (/^[A-Za-z][A-Za-z0-9_ ]{1,60}$/.test(alias) && !GENERIC_ALIAS.test(alias)) {
    const words = alias.replace(/_+/g, ' ').replace(/\s+/g, ' ').trim().toLowerCase()
    return words.charAt(0).toUpperCase() + words.slice(1)
  }
  const asked = question.replace(/\s+/g, ' ').trim()
  return asked.length > TITLE_MAX ? `${asked.slice(0, TITLE_MAX - 1).trimEnd()}…` : asked
}

export const pinCandidates = (parts: readonly ToolPart[], question: string): PinCandidate[] =>
  parts.flatMap((part) => {
    if (part.state === 'output-error' || part.result === undefined) return []
    const sql = queryStatement(part.tool, part.args)
    if (!sql) return []
    const parsed = parsedResult(part.result)
    if (singleNumber(parsed) === null) return []
    return [{ sql, title: tileTitle(onlyColumn(parsed), question) }]
  })

export const lastPinCandidate = (
  parts: readonly ToolPart[],
  question: string,
): PinCandidate | null => pinCandidates(parts, question).at(-1) ?? null

export const pinFailureCopy = (error: string): string => {
  switch (error) {
    case 'pin_limit':
      return 'Home is full. Remove a tile there to pin another.'
    case 'not_a_single_number':
      return 'Only a result of one number can be pinned.'
    case 'view_as_read_only':
      return "You can't pin while viewing as someone else."
    default:
      return "Couldn't pin this to Home. Try again."
  }
}
