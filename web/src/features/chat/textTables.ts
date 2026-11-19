import type { JsonValue } from '../../api/chatFrames'
import { splitMarkdownTables } from './markdownTables'
import type { ResultRow } from './toolText'

export interface TextTable {
  columns: string[]
  rows: ResultRow[]
}

const HAS_WORD = /[\p{L}\p{N}]/u
const CELL_EDGE = /^[│┃║]|[│┃║]$/g
const CELL_SPLIT = /\s*[│┃║]\s*/
const NUMBER = /^-?(0|[1-9]\d{0,2}(,\d{3})+|[1-9]\d*)(\.\d+)?$/
const ROWS_FOOTER = /^\d[\d,]*\s+rows?\b/i
const TYPE_WORD =
  /^(varchar|text|string|u?(tiny|small|big|huge)?int(eger)?(8|16|32|64|128)?|double|float|real|decimal(\(\d+,\s*\d+\))?|numeric|bool(ean)?|date|time|timestamp|timestamptz|timestamp with time zone|interval|blob|uuid|json)$/i

const valueOf = (text: string): JsonValue => {
  if (!NUMBER.test(text)) return text
  const value = Number(text.replace(/,/g, ''))
  return Number.isInteger(value) && !Number.isSafeInteger(value) ? text : value
}

const toRows = (columns: string[], cells: string[][]): ResultRow[] =>
  cells.map((row) =>
    Object.fromEntries(columns.map((column, at) => [column, valueOf(row[at] ?? '')])),
  )

export const unique = (columns: string[]) => {
  const seen = new Map<string, number>()
  return columns.map((column) => {
    const name = column || 'column'
    const count = seen.get(name) ?? 0
    seen.set(name, count + 1)
    return count === 0 ? name : `${name} ${count + 1}`
  })
}

const cellsOf = (line: string) =>
  line
    .replace(CELL_EDGE, '')
    .split(CELL_SPLIT)
    .map((cell) => cell.trim())

const joined = (rows: string[][]) =>
  rows.reduce((merged, row) =>
    merged.map((cell, at) => [cell, row[at] ?? ''].filter(Boolean).join(' ')),
  )

const isContinuation = (row: string[]) =>
  row.some((cell) => cell === '') &&
  row.some(Boolean) &&
  row.every((cell) => cell === '' || !NUMBER.test(cell))

const boxTable = (text: string): TextTable | null => {
  const head: string[][] = []
  const body: string[][] = []
  let ruled = false
  for (const raw of text.split('\n')) {
    const line = raw.trim()
    if (!line) continue
    if (!HAS_WORD.test(line)) {
      if (head.length > 0) ruled = true
      continue
    }
    if (!/[│┃║]/.test(line)) continue
    const cells = cellsOf(line)
    if (!ruled) head.push(cells)
    else body.push(cells)
  }
  const firstHead = head[0]
  if (!firstHead || firstHead.length === 0) return null
  const width = firstHead.length
  const header = joined(
    head.filter(
      (row, at) => row.length === width && (at === 0 || !row.every((cell) => TYPE_WORD.test(cell))),
    ),
  )
  const rows: string[][] = []
  for (const row of body) {
    if (row.length !== width) continue
    if (width === 1 && ROWS_FOOTER.test(row[0] ?? '')) continue
    const previous = rows[rows.length - 1]
    if (previous && isContinuation(row)) {
      rows[rows.length - 1] = joined([previous, row])
      continue
    }
    rows.push(row)
  }
  const typed = rows[0]?.every((cell) => TYPE_WORD.test(cell)) ?? false
  const data = typed ? rows.slice(1) : rows
  if (data.length === 0) return null
  const columns = unique(header)
  return { columns, rows: toRows(columns, data) }
}

const pipeTable = (text: string): TextTable | null => {
  const block = splitMarkdownTables(text).find((part) => part.kind === 'table')
  if (!block || block.kind !== 'table' || block.rows.length === 0) return null
  const columns = unique(block.head)
  return { columns, rows: toRows(columns, block.rows) }
}

export const textTableOf = (text: string): TextTable | null =>
  /[│┃║]/.test(text) ? boxTable(text) : pipeTable(text)
