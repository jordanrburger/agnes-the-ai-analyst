import type { ToolPart } from './model'
import type { Segment } from './segments'
import { documentsOf, type FoundDocument } from './foundDocuments'
import { plainToolName, readableName, stepLabels } from './stepLabels'
import type { JsonValue } from '../../api/chatFrames'
import { textTableOf } from './textTables'
import { resultView, unwrapped, type ResultRow } from './toolText'

export interface AnswerTable {
  key: string
  columns: readonly string[]
  rows: readonly ResultRow[]
  truncated: boolean
}

const LOOKUP_TOOLS: ReadonlySet<string> = new Set(['query', 'artifact_query', 'crm_query'])

const LOOKUP_COMMAND = /^\s*agnes\s+(query|snapshot\s+query)\b/

const DOCUMENT_READERS: ReadonlySet<string> = new Set([
  'skill_read',
  'documentation_get',
  'documentation_search',
  'artifact_read',
  'artifact_page_read',
  'artifact_page_section_read',
  'store_read_markdown',
  'knowledge_search',
  'collections_search',
  'collection_file_read',
  'WebFetch',
  'Read',
])

const FILE_PRINT = /^\s*(cat|head|tail|less|more|sed)\b/

const readsDocument = (part: ToolPart) => {
  const bare = plainToolName(part.tool)
  if (DOCUMENT_READERS.has(bare)) return true
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  return bare === 'Bash' && FILE_PRINT.test(command)
}

export const isDataLookup = (part: ToolPart) => {
  const bare = plainToolName(part.tool)
  if (LOOKUP_TOOLS.has(bare)) return true
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  return bare === 'Bash' && LOOKUP_COMMAND.test(command)
}

const SCHEMA_COLUMNS =
  /^(column_name|data_type|column_type|is_nullable|ordinal_position|table_schema)$/i

const schemaShaped = (columns: readonly string[]) =>
  columns.filter((column) => SCHEMA_COLUMNS.test(column)).length >= 2

const wasTruncated = (result: ToolPart['result']) => {
  const value = result === undefined ? undefined : unwrapped(result)
  return (
    typeof value === 'object' &&
    value !== null &&
    !Array.isArray(value) &&
    (value as Record<string, JsonValue>).truncated === true
  )
}

export const isSingleValue = (table: AnswerTable) =>
  table.rows.length === 1 && table.columns.length === 1

export const singleValueOf = (table: AnswerTable): number | null => {
  const column = table.columns[0]
  const value = column === undefined ? undefined : table.rows[0]?.[column]
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

export const answerTableOf = (part: ToolPart): AnswerTable | null => {
  if (part.state !== 'output-available' || readsDocument(part)) return null
  const lookup = isDataLookup(part)
  const view = resultView(part.result)
  const shape =
    view.kind === 'table' && lookup
      ? { columns: view.columns, rows: view.rows, clipped: false }
      : view.kind === 'console' || view.kind === 'markdown'
        ? textTableOf(view.text)
        : null
  if (!shape || shape.rows.length === 0) return null
  if (schemaShaped(shape.columns)) return null
  return {
    key: part.tool_use_id,
    columns: shape.columns,
    rows: shape.rows,
    truncated: wasTruncated(part.result) || shape.clipped === true,
  }
}

const words = (text: string) =>
  text
    .toLowerCase()
    .replace(/[_\s]+/g, ' ')
    .trim()

const TABLE_ROW = /^\s*\|(.+)\|\s*$/gm

const firstValues = (table: AnswerTable) => {
  const row = table.rows[0]
  return row
    ? table.columns
        .map((column) => row[column])
        .filter((value) => value !== null && value !== undefined && value !== '')
        .map((value) => words(String(value)))
        .filter((value) => value.length >= 2)
    : []
}

export const writtenOut = (table: AnswerTable, answer: string) => {
  const heads = table.columns.slice(0, 3).map(words)
  const values = firstValues(table)
  for (const match of answer.matchAll(TABLE_ROW)) {
    const cells = (match[1] ?? '').split('|').map(words)
    if (heads.every((head) => cells.includes(head))) return true
    const hits = values.filter((value) => cells.some((cell) => cell.includes(value))).length
    if (values.length >= 2 && hits >= Math.min(2, values.length)) return true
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

const FORMULA = /^[=+\-@\t\r]/

const inert = (cell: string) =>
  FORMULA.test(cell) && !/^[-+]?(\d+(\.\d*)?|\.\d+)(e[-+]?\d+)?$/i.test(cell) ? `'${cell}` : cell

const csvCell = (raw: string) => {
  const cell = inert(raw)
  return /[",\n\r]/.test(cell) ? `"${cell.replace(/"/g, '""')}"` : cell
}

const tsvCell = (raw: string) => inert(raw).replace(/[\t\r\n]+/g, ' ')

export const tableCsv = (table: AnswerTable) => delimited(table, ',', csvCell)

export const tableTsv = (table: AnswerTable) => delimited(table, '\t', tsvCell)

const tableTitle = (part: ToolPart) => {
  const past = stepLabels(part.tool, part.args).past
  return past === 'Looked up data' || (!isDataLookup(part) && !past.startsWith('Looked up '))
    ? 'Result'
    : readableName(past.replace(/^Looked up /, ''))
}

export const tableFileName = (part: ToolPart) =>
  stepLabels(part.tool, part.args)
    .past.replace(/^Looked up /, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '') || 'agnes-table'

const UNFORMATTED = /(^|_)(id|year|code|zip|postal|phone)$/i

export type AnswerExtra =
  | { kind: 'documents'; key: string; documents: FoundDocument[] }
  | { kind: 'table'; key: string; table: AnswerTable; name: string; title: string }
  | { kind: 'number'; key: string; value: number; part: ToolPart; column: string; source: string }

const sourceOf = (part: ToolPart) => {
  const past = stepLabels(part.tool, part.args).past
  if (past === 'Looked up data') return 'From your data'
  return past.replace(/^Looked up /, 'From ')
}

export const answerExtras = (
  segments: readonly { key: string; parts: readonly ToolPart[] }[],
  answer: string,
): Map<string, AnswerExtra[]> => {
  const extras = new Map<string, AnswerExtra[]>()
  for (const segment of segments) {
    const found = segment.parts.flatMap((part) => {
      const table = answerTableOf(part)
      return table ? [{ part, table }] : []
    })
    const shown: AnswerExtra[] = segment.parts.flatMap((part) => {
      const documents = documentsOf(part)
      return documents.length > 0
        ? [{ kind: 'documents' as const, key: part.tool_use_id, documents }]
        : []
    })
    for (const { part, table } of found) {
      const column = table.columns[0] ?? ''
      const value = isSingleValue(table) ? singleValueOf(table) : null
      if (value !== null) {
        if (found.length === 1 && isDataLookup(part) && !UNFORMATTED.test(column))
          shown.push({
            kind: 'number',
            key: part.tool_use_id,
            value,
            part,
            column,
            source: sourceOf(part),
          })
      } else if (!isSingleValue(table) && !writtenOut(table, answer)) {
        shown.push({
          kind: 'table',
          key: part.tool_use_id,
          table,
          name: tableFileName(part),
          title: tableTitle(part),
        })
      }
    }
    if (shown.length > 0) extras.set(segment.key, shown)
  }
  return extras
}

export const settledExtras = (segments: readonly Segment[]): Map<string, AnswerExtra[]> => {
  const closed = segments.flatMap((segment, index) =>
    segment.kind === 'steps' && segments.slice(index + 1).some((later) => later.kind === 'text')
      ? [segment]
      : [],
  )
  return new Map(
    [...answerExtras(closed, '')].flatMap(([key, shown]) => {
      const kept = shown.filter((extra) => extra.kind !== 'table')
      return kept.length > 0 ? [[key, kept] as const] : []
    }),
  )
}
