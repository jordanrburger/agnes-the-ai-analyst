import type { ToolPart } from './model'
import type { Segment } from './segments'
import { documentsOf, type FoundDocument } from './foundDocuments'
import { plainToolName, readableName, stepLabels } from './stepLabels'
import type { JsonValue } from '../../api/chatFrames'
import { splitViews } from './genui/fence'
import { parseView, type ViewBlock } from './genui/schema'
import { textTableOf } from './textTables'
import { resultView, unwrapped, type ResultRow } from './toolText'
import { restrictedResultOf } from '../package-access/packageAccessCardResult'
import { formatAbsolute, formatMonth } from '../../patterns/timeFormat'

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

const UNFORMATTED = /(^|_)(id|year|code|zip|postal|phone)$/i

const isOneCell = (table: AnswerTable) => table.rows.length === 1 && table.columns.length === 1

const CALENDAR_DAY = /^(\d{4}-\d{2}-\d{2})(?:[ T]00:00(?::00(?:\.0+)?)?(?:Z|[+-]00:?00)?)?$/
const MOST_LABELS = 3

const MONTH_COLUMN = /month/i

const labelOf = (column: string, value: ResultRow[string]): string | null => {
  if (value === null || value === undefined || value === '') return null
  if (typeof value !== 'string') return String(value)
  const day = CALENDAR_DAY.exec(value.trim())?.[1]
  if (!day) return value
  const date = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(date.getTime()) || date.toISOString().slice(0, 10) !== day) return value
  return MONTH_COLUMN.test(column) && day.endsWith('-01')
    ? formatMonth(day)
    : formatAbsolute(day, { dateOnly: true })
}

export interface KeyNumber {
  value: number
  column: string
  labels: string[]
}

export const keyNumberOf = (table: AnswerTable): KeyNumber | null => {
  const row = table.rows[0]
  if (
    (table.truncated && table.columns.length > 1) ||
    table.rows.length !== 1 ||
    !row ||
    table.columns.length > MOST_LABELS + 1
  )
    return null
  const measures = table.columns.filter((column) => {
    const value = row[column]
    return typeof value === 'number' && Number.isFinite(value) && !UNFORMATTED.test(column)
  })
  const column = measures[0]
  if (measures.length !== 1 || column === undefined) return null
  const labels = table.columns
    .filter((other) => other !== column)
    .flatMap((other) => {
      const label = labelOf(other, row[other])
      return label === null ? [] : [label]
    })
  return { value: row[column] as number, column, labels }
}

const emptyOrZero = (rows: readonly ResultRow[]) =>
  rows.every((row) => Object.values(row).every((cell) => cell === null || cell === 0))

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
  if (restrictedResultOf(part) && emptyOrZero(shape.rows)) return null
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

const viewRows = (blocks: readonly ViewBlock[]): string[][] =>
  blocks.flatMap((block): string[][] => {
    if (block.type === 'tabs') return block.tabs.flatMap((tab) => viewRows(tab.blocks))
    if (block.type === 'section') return viewRows(block.blocks)
    if (block.type === 'table')
      return [
        block.columns.map((column) => column.label ?? column.key),
        block.columns.map((column) => column.key),
        ...block.rows.map((row) => block.columns.map((column) => String(row[column.key] ?? ''))),
      ]
    if (block.type === 'chart') {
      const keys = [block.x, ...(block.split ? [block.split] : []), ...block.series]
      return [keys, ...block.data.map((row) => keys.map((key) => String(row[key] ?? '')))]
    }
    return []
  })

const shownRows = (blocks: readonly ViewBlock[], type: 'table' | 'chart'): number =>
  blocks.reduce((total, block) => {
    if (block.type === 'tabs')
      return total + Math.max(0, ...block.tabs.map((tab) => shownRows(tab.blocks, type)))
    if (block.type === 'section') return total + shownRows(block.blocks, type)
    if (block.type === 'table' && type === 'table') return total + block.rows.length
    if (block.type === 'chart' && type === 'chart') return total + block.data.length
    return total
  }, 0)

const answerRows = (answer: string, need: number): string[][] => {
  const views = splitViews(answer).flatMap((piece) =>
    piece.kind === 'view' ? [parseView(piece.source)?.view.blocks ?? []] : [],
  )
  const shown = views.reduce(
    (total, blocks) => total + Math.max(shownRows(blocks, 'table'), shownRows(blocks, 'chart')),
    0,
  )
  return [
    ...[...answer.matchAll(TABLE_ROW)].map((match) => (match[1] ?? '').split('|')),
    ...(shown >= need ? views.flatMap((blocks) => viewRows(blocks)) : []),
  ]
}

const figuresOf = (blocks: readonly ViewBlock[]): number[] =>
  blocks.flatMap((block): number[] => {
    if (block.type === 'tabs') return block.tabs.flatMap((tab) => figuresOf(tab.blocks))
    if (block.type === 'section') return figuresOf(block.blocks)
    if (block.type === 'metrics')
      return block.items.flatMap((item) => (typeof item.value === 'number' ? [item.value] : []))
    if (block.type === 'table')
      return block.rows.flatMap((row) =>
        block.columns.flatMap((column) => {
          const value = row[column.key]
          return typeof value === 'number' ? [value] : []
        }),
      )
    if (block.type === 'chart')
      return block.data.flatMap((row) =>
        (block.kind === 'pie' ? block.series.slice(0, 1) : block.series).flatMap((key) => {
          const value = row[key]
          return typeof value === 'number' ? [value] : []
        }),
      )
    return []
  })

const viewShows = (answer: string, value: number) =>
  splitViews(answer).some(
    (piece) =>
      piece.kind === 'view' &&
      figuresOf(parseView(piece.source)?.view.blocks ?? []).some((figure) => figure === value),
  )

export const writtenOut = (table: AnswerTable, answer: string) => {
  const heads = table.columns.slice(0, 3).map(words)
  const values = firstValues(table)
  for (const row of answerRows(answer, table.rows.length)) {
    const cells = row.map(words)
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

export type AnswerExtra =
  | { kind: 'documents'; key: string; documents: FoundDocument[] }
  | { kind: 'table'; key: string; table: AnswerTable; name: string; title: string }
  | {
      kind: 'number'
      key: string
      value: number
      part: ToolPart
      column: string
      labels: string[]
      source: string
    }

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
      const number = found.length === 1 && isDataLookup(part) ? keyNumberOf(table) : null
      if (number && viewShows(answer, number.value)) continue
      if (number)
        shown.push({
          kind: 'number',
          key: part.tool_use_id,
          value: number.value,
          part,
          column: number.column,
          labels: number.labels,
          source: sourceOf(part),
        })
      else if (!isOneCell(table) && !writtenOut(table, answer)) {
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
