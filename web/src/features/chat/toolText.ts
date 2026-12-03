import type { JsonValue } from '../../api/chatFrames'
import { maskSecrets, maskSecretText } from './secretMask'
import { formatNumber } from '../../patterns/numberFormat'
import { currentBrand } from '../../brand'

export const ARGS_PREVIEW_CHARS = 4000
export const TEXT_PREVIEW_CHARS = 280
export const TABLE_PREVIEW_ROWS = 5
export const TABLE_MAX_ROWS = 500
const ERROR_LINE_CHARS = 300

export type ResultRow = Record<string, JsonValue>

export type ResultView =
  | { kind: 'none' }
  | { kind: 'error'; text: string }
  | { kind: 'table'; columns: string[]; rows: ResultRow[] }
  | { kind: 'console'; text: string }
  | { kind: 'markdown'; text: string }
  | { kind: 'json'; text: string }

export interface ArgPanel {
  label: string
  code: string
}

export interface ConnectTarget {
  label: string
  href: string
  sourceId: string
}

const CONSOLE_TABLE = /[─-╿]/
const STEP_ERROR_PREFIX = /^(error executing tool \S+:|error:|\d{3} [a-z ]+ —|[a-z ]*error:)\s*/i
const NOT_CONNECTED =
  /You are not connected to '([^']+)'\..*?\/(?:settings|me)\/connections\?source=([A-Za-z0-9_.:-]+)/
const UNFORMATTED_COLUMN = /(^|_)(id|year|yr|code|zip|postcode|phone)s?($|_)/i

const isRecord = (value: JsonValue | undefined): value is Record<string, JsonValue> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const envelopeText = (value: JsonValue): string | null => {
  if (!isRecord(value) || !Array.isArray(value.content)) return null
  const texts = value.content.flatMap((item) =>
    isRecord(item) && item.type === 'text' && typeof item.text === 'string' ? [item.text] : [],
  )
  return texts.length > 0 ? texts.join('\n') : null
}

const parseJson = (text: string): JsonValue | undefined => {
  const trimmed = text.trim()
  if (!trimmed.startsWith('{') && !trimmed.startsWith('[')) return undefined
  try {
    const parsed: JsonValue = JSON.parse(trimmed)
    return parsed
  } catch {
    return undefined
  }
}

const unwrapOnce = (result: JsonValue): JsonValue => {
  const text = typeof result === 'string' ? result : envelopeText(result)
  return text === null ? result : (parseJson(text) ?? text)
}

export const unwrapped = (result: JsonValue): JsonValue => {
  const first = unwrapOnce(result)
  return typeof result === 'string' && first !== result && envelopeText(first) !== null
    ? unwrapOnce(first)
    : first
}

const resultString = (result: JsonValue | undefined): string => {
  if (result === undefined || result === null) return ''
  const value = unwrapped(result)
  return typeof value === 'string' ? value : ''
}

const keyedRows = (value: JsonValue): ResultRow[] | null => {
  if (Array.isArray(value)) {
    return value.length > 0 && value.every(isRecord) ? value.filter(isRecord) : null
  }
  if (!isRecord(value)) return null
  if (Array.isArray(value.columns) && Array.isArray(value.rows)) {
    const columns = value.columns.map((c) => (typeof c === 'string' ? c : JSON.stringify(c)))
    return value.rows
      .filter(Array.isArray)
      .map((row) => Object.fromEntries(columns.map((c, i) => [c, row[i] ?? null])))
  }
  if (Array.isArray(value.data) && value.data.length > 0 && value.data.every(isRecord)) {
    return value.data.filter(isRecord)
  }
  return null
}

const tableOf = (value: JsonValue): ResultView | null => {
  const rows = keyedRows(value)
  const first = rows?.[0]
  if (!rows || !first) return null
  const columns =
    isRecord(value) && Array.isArray(value.columns)
      ? value.columns.map((c) => (typeof c === 'string' ? c : JSON.stringify(c)))
      : Object.keys(first)
  return columns.length > 0 ? { kind: 'table', columns, rows } : null
}

export const resultView = (result: JsonValue | undefined, isError = false): ResultView => {
  if (result === undefined || result === null || result === '') return { kind: 'none' }
  const value = unwrapped(result)
  if (typeof value === 'string') {
    const text = maskSecretText(value)
    if (!text.trim()) return { kind: 'none' }
    if (isError) return { kind: 'error', text }
    if (CONSOLE_TABLE.test(text)) return { kind: 'console', text: text.replace(/\s+$/, '') }
    return { kind: 'markdown', text }
  }
  const masked = maskSecrets(value)
  return tableOf(masked) ?? { kind: 'json', text: JSON.stringify(masked, null, 2) }
}

export const cellText = (column: string, value: JsonValue | undefined): string => {
  if (value === null || value === undefined) return ''
  if (typeof value === 'number' && Number.isFinite(value) && !UNFORMATTED_COLUMN.test(column)) {
    return value !== 0 && Math.abs(value) < 1e-6
      ? String(value)
      : formatNumber(value, { digits: 20 })
  }
  return typeof value === 'string' ? value : JSON.stringify(value)
}

const escapeCell = (text: string) => text.replace(/\|/g, '\\|').replace(/\r?\n/g, ' ')

export const tableMarkdown = (columns: readonly string[], rows: readonly ResultRow[]): string =>
  [
    `| ${columns.map(escapeCell).join(' | ')} |`,
    `| ${columns.map(() => '---').join(' | ')} |`,
    ...rows.map((row) => `| ${columns.map((c) => escapeCell(cellText(c, row[c]))).join(' | ')} |`),
  ].join('\n')

export const semanticWarnings = (result: JsonValue | undefined): string => {
  if (result === undefined || result === null) return ''
  const value = unwrapped(result)
  if (!isRecord(value)) return ''
  const validation = value.semantic_validation
  if (!isRecord(validation) || !Array.isArray(validation.warnings)) return ''
  return validation.warnings.filter((w) => typeof w === 'string').join(' ')
}

const jsonText = (value: JsonValue) => JSON.stringify(maskSecrets(value), null, 2)

export const argPanels = (args: Record<string, JsonValue>): ArgPanel[] => {
  const code = (['command', 'sql'] as const).flatMap((key) => {
    const value = args[key]
    return typeof value === 'string' && value.trim()
      ? [
          {
            key,
            panel: { label: key === 'command' ? 'Command' : 'SQL', code: maskSecretText(value) },
          },
        ]
      : []
  })
  const taken = new Set<string>(code.map((c) => c.key))
  const rest = Object.fromEntries(Object.entries(args).filter(([key]) => !taken.has(key)))
  const restPanel =
    Object.keys(rest).length > 0 || code.length === 0
      ? Object.keys(args).length === 0
        ? []
        : [{ label: code.length > 0 ? 'Other args' : 'Args', code: jsonText(rest) }]
      : []
  return [...code.map((c) => c.panel), ...restPanel]
}

export const argsText = (args: Record<string, JsonValue>): string =>
  Object.keys(args).length === 0 ? '' : jsonText(args)

export const looksLikeToolError = (result: JsonValue | undefined): boolean => {
  if (typeof result === 'string')
    return /^(error|traceback)/.test(result.slice(0, 12).trim().toLowerCase())
  if (!isRecord(result)) return false
  return result.is_error === true || (typeof result.error === 'string' && result.error !== '')
}

export const notConnectedTarget = (result: JsonValue | undefined): ConnectTarget | null => {
  const match = NOT_CONNECTED.exec(resultString(result))
  if (!match?.[1] || !match[2]) return null
  return {
    label: match[1],
    sourceId: match[2],
    href: `/library?view=connections&sel=${encodeURIComponent(`mcp_source:${match[2]}`)}`,
  }
}

export const plainStepError = (line: string): string => {
  let text = line
  for (let pass = 0; pass < 6; pass += 1) {
    const next = text.replace(STEP_ERROR_PREFIX, '')
    if (next === text) break
    text = next
  }
  if (!text.trim()) return line
  return text.charAt(0).toUpperCase() + text.slice(1)
}

const ERROR_FIELDS = ['message', 'detail', 'error'] as const

const errorText = (result: JsonValue | undefined): string => {
  if (result === undefined || result === null) return ''
  const value = unwrapped(result)
  if (typeof value === 'string') return value
  if (!isRecord(value)) return ''
  const field = ERROR_FIELDS.map((key) => value[key]).find(
    (text): text is string => typeof text === 'string' && text.trim() !== '',
  )
  return field ?? ''
}

const FRIENDLY_ERRORS: readonly (readonly [RegExp, string | ((brand: string) => string)])[] = [
  [/graph_disabled/i, 'Company knowledge search is turned off. An admin can turn it on.'],
  [/search_unavailable/i, 'Document search was unavailable.'],
  [/capped_no_match/i, 'Document search ran out of time before it finished.'],
  [/no_usable_term/i, 'That search was too general to run.'],
  [
    /remote_scan_too_many_rows/i,
    'That table is too large to query live, and a narrower question will not change that. An admin can register it as materialized with a date window.',
  ],
  [
    /remote_scan_too_large|scan (cap|limit)|bytes? (billed|scanned) .*(limit|exceed)/i,
    'That question would scan too much data. Try narrowing it.',
  ],
  [
    /table with name .+ does not exist|no table with|unknown table/i,
    (brand) => `${brand} looked for a table that doesn't exist here.`,
  ],
  [
    /binder error|parser error|catalog error|conversion error|syntax error|not found in from clause|column .+ (not found|does not exist)/i,
    "That lookup didn't work.",
  ],
  [/timed? ?out|timeout|deadline exceeded/i, 'That took too long and timed out.'],
  [/^\W*429\b|rate.?limit|too many requests/i, 'Too many requests right now.'],
  [/^\W*40[13]\b|\bforbidden\b|\bunauthori[sz]ed\b/i, "You don't have access to that."],
  [/^\W*404\b/, "That couldn't be found."],
  [/^\W*400\b|bad request/i, "That lookup didn't work."],
  [
    /^\W*5\d\d\b|internal server error|service unavailable|bad gateway/i,
    'The service had a problem. Try again in a moment.',
  ],
]

const TECHNICAL = /[{}[\]<>]|https?:\/\/|^\w+_\w+:|::|traceback|exception|errno|\.py\b/i

export const friendlyStepError = (line: string): string => {
  const known = FRIENDLY_ERRORS.find(([pattern]) => pattern.test(line))
  if (known) {
    const text = known[1]
    return typeof text === 'string' ? text : text(currentBrand().full)
  }
  return TECHNICAL.test(line) ? "That step didn't work." : line
}

export const errorLine = (result: JsonValue | undefined, friendly = true): string => {
  const target = notConnectedTarget(result)
  if (target) return `${target.label} isn't connected for you yet.`
  const first = errorText(result).trim().split('\n')[0] ?? ''
  if (!first) return ''
  const plain = plainStepError(maskSecretText(first))
  return (friendly ? friendlyStepError(plain) : plain).slice(0, ERROR_LINE_CHARS)
}

const WAITING_ON_CARD = /\(admin_change_waiting_on_card\)|"code":\s*"admin_change_waiting_on_card"/

export const sentToCard = (result: JsonValue | undefined): boolean =>
  result !== undefined &&
  result !== null &&
  WAITING_ON_CARD.test(typeof result === 'string' ? result : JSON.stringify(result))

export const isFailedResult = (
  isError: boolean | null | undefined,
  result: JsonValue | undefined,
): boolean =>
  !sentToCard(result) &&
  (isError === true ||
    (isError !== false && looksLikeToolError(result)) ||
    notConnectedTarget(result) !== null)
