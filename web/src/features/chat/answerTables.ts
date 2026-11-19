import type { ToolPart } from './model'
import { plainToolName, stepLabels } from './stepLabels'
import type { JsonValue } from '../../api/chatFrames'
import { resultView, type ResultRow } from './toolText'

export interface AnswerTable {
  key: string
  columns: readonly string[]
  rows: readonly ResultRow[]
}

const LOOKUP_TOOLS: ReadonlySet<string> = new Set(['query', 'artifact_query', 'crm_query'])

const LOOKUP_COMMAND = /^\s*agnes\s+(query|snapshot\s+query)\b/

export const isDataLookup = (part: ToolPart) => {
  const bare = plainToolName(part.tool)
  if (LOOKUP_TOOLS.has(bare)) return true
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  return bare === 'Bash' && LOOKUP_COMMAND.test(command)
}

export const isSingleValue = (table: AnswerTable) =>
  table.rows.length === 1 && table.columns.length === 1

export const singleValueOf = (table: AnswerTable): number | null => {
  const column = table.columns[0]
  const value = column === undefined ? undefined : table.rows[0]?.[column]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

export const answerTableOf = (part: ToolPart): AnswerTable | null => {
  if (part.state !== 'output-available' || !isDataLookup(part)) return null
  const view = resultView(part.result)
  if (view.kind !== 'table' || view.rows.length === 0) return null
  return { key: part.tool_use_id, columns: view.columns, rows: view.rows }
}

const words = (text: string) =>
  text
    .toLowerCase()
    .replace(/[_\s]+/g, ' ')
    .trim()

const TABLE_ROW = /^\s*\|(.+)\|\s*$/gm

export const writtenOut = (table: AnswerTable, answer: string) => {
  const heads = table.columns.slice(0, 3).map(words)
  for (const match of answer.matchAll(TABLE_ROW)) {
    const cells = (match[1] ?? '').split('|').map(words)
    if (heads.every((head) => cells.includes(head))) return true
  }
  return false
}

const rawCell = (value: JsonValue | undefined): string => {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return JSON.stringify(value)
}

const delimited = (table: AnswerTable, separator: string, quote: (cell: string) => string) =>
  [
    table.columns.map(quote).join(separator),
    ...table.rows.map((row) =>
      table.columns.map((column) => quote(rawCell(row[column]))).join(separator),
    ),
  ].join('\n')

const csvCell = (cell: string) => (/[",\n\r]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell)

const tsvCell = (cell: string) => cell.replace(/[\t\r\n]+/g, ' ')

export const tableCsv = (table: AnswerTable) => delimited(table, ',', csvCell)

export const tableTsv = (table: AnswerTable) => delimited(table, '\t', tsvCell)

export const tableFileName = (part: ToolPart) =>
  stepLabels(part.tool, part.args)
    .past.replace(/^Looked up /, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '') || 'agnes-table'
