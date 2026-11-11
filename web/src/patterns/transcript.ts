import { formatNumber, formatUsd as dollars } from './numberFormat'
export interface TranscriptUsage {
  input?: number | null
  output?: number | null
  cache_read?: number | null
  cache_creation?: number | null
}

interface TranscriptEventBase {
  ts?: string | null
  uuid?: string | null
  model?: string | null
  is_meta?: boolean | null
  usage?: TranscriptUsage | null
}

export interface TranscriptTextEvent extends TranscriptEventBase {
  kind: 'text'
  role?: string | null
  text: string
}

export interface TranscriptToolUseEvent extends TranscriptEventBase {
  kind: 'tool_use'
  tool_name?: string | null
  tool_use_id?: string | null
  input?: unknown
}

export interface TranscriptToolResultEvent extends TranscriptEventBase {
  kind: 'tool_result'
  tool_name?: string | null
  tool_use_id?: string | null
  text: string
  is_error: boolean
  duration_ms?: number | null
}

export type TranscriptEvent =
  | TranscriptTextEvent
  | TranscriptToolUseEvent
  | TranscriptToolResultEvent

export interface TextCard {
  group: 'text'
  ev: TranscriptTextEvent
  key: number
}

export interface ToolCard {
  group: 'tool'
  call: TranscriptToolUseEvent | null
  result: TranscriptToolResultEvent | null
  key: number
  resultKey?: number
}

export type TranscriptCard = TextCard | ToolCard

export interface TranscriptTurn {
  key: string
  index: number
  cards: TranscriptCard[]
  prompt: string | null
  reply: string | null
  toolCount: number
  errorCount: number
  models: string[]
  tokens: number | null
  wallMs: number
}

export type TranscriptRun =
  | { type: 'card'; card: TranscriptCard }
  | { type: 'run'; key: number; cards: ToolCard[]; errors: number }

export function buildCards(events: readonly TranscriptEvent[]): TranscriptCard[] {
  const firstResult = new Map<string, number>()
  events.forEach((ev, i) => {
    if (ev.kind === 'tool_result' && ev.tool_use_id && !firstResult.has(ev.tool_use_id)) {
      firstResult.set(ev.tool_use_id, i)
    }
  })
  const consumed = new Set<number>()
  const cards: TranscriptCard[] = []
  events.forEach((ev, i) => {
    if (ev.kind === 'tool_use') {
      const ri = ev.tool_use_id ? firstResult.get(ev.tool_use_id) : undefined
      const merged = ri !== undefined && ri > i
      if (merged) consumed.add(ri)
      const answer = merged ? events[ri] : undefined
      cards.push({
        group: 'tool',
        call: ev,
        result: answer?.kind === 'tool_result' ? answer : null,
        key: i,
        ...(merged ? { resultKey: ri } : {}),
      })
    } else if (ev.kind === 'tool_result') {
      if (!consumed.has(i)) cards.push({ group: 'tool', call: null, result: ev, key: i })
    } else {
      cards.push({ group: 'text', ev, key: i })
    }
  })
  return cards
}

function isTurnStart(card: TranscriptCard): card is TextCard {
  return card.group === 'text' && card.ev.role === 'user' && !card.ev.is_meta
}

export function isInjected(card: TranscriptCard): boolean {
  return card.group === 'text' && !!card.ev.is_meta
}

export function isErrorCard(card: TranscriptCard): boolean {
  return card.group === 'tool' && !!card.result?.is_error
}

function cardEvents(card: TranscriptCard): TranscriptEvent[] {
  if (card.group === 'text') return [card.ev]
  return [card.call, card.result].filter((ev): ev is NonNullable<typeof ev> => ev !== null)
}

function timestamp(iso: string | null | undefined): number | null {
  if (!iso) return null
  const t = Date.parse(iso)
  return Number.isNaN(t) ? null : t
}

function summarize(key: string, index: number, cards: TranscriptCard[]): TranscriptTurn {
  let prompt: string | null = null
  let reply: string | null = null
  let toolCount = 0
  let errorCount = 0
  let tokens: number | null = null
  const models: string[] = []
  let lo = Infinity
  let hi = -Infinity
  for (const card of cards) {
    if (card.group === 'tool') {
      if (card.call) toolCount++
      if (isErrorCard(card)) errorCount++
    } else if (card.ev.role === 'user' && key !== '_start' && card.ev.uuid === key) {
      prompt = prompt === null ? card.ev.text : `${prompt}\n${card.ev.text}`
    } else if (card.ev.role === 'assistant') {
      reply = card.ev.text
    }
    for (const ev of cardEvents(card)) {
      const ms = isInjected(card) ? null : timestamp(ev.ts)
      if (ms !== null) {
        lo = Math.min(lo, ms)
        hi = Math.max(hi, ms)
      }
      if (ev.model && !models.includes(ev.model)) models.push(ev.model)
      if (ev.usage) {
        const u = ev.usage
        tokens =
          (tokens ?? 0) +
          (u.input ?? 0) +
          (u.output ?? 0) +
          (u.cache_read ?? 0) +
          (u.cache_creation ?? 0)
      }
    }
  }
  return {
    key,
    index,
    cards,
    prompt,
    reply,
    toolCount,
    errorCount,
    models,
    tokens,
    wallMs: hi >= lo ? hi - lo : 0,
  }
}

export function buildTurns(events: readonly TranscriptEvent[]): TranscriptTurn[] {
  const groups: { key: string; cards: TranscriptCard[] }[] = []
  let cur: { key: string; cards: TranscriptCard[] } | null = null
  for (const card of buildCards(events)) {
    const sameLine = cur !== null && isTurnStart(card) && !!card.ev.uuid && cur.key === card.ev.uuid
    if (isTurnStart(card) && !sameLine) {
      cur = { key: card.ev.uuid || `_idx${card.key}`, cards: [] }
      groups.push(cur)
    } else if (cur === null) {
      cur = { key: '_start', cards: [] }
      groups.push(cur)
    }
    cur.cards.push(card)
  }
  const offset = groups[0]?.key === '_start' ? 0 : 1
  return groups.map((g, i) => summarize(g.key, g.key === '_start' ? 0 : i + offset, g.cards))
}

export function toolRuns(cards: readonly TranscriptCard[]): TranscriptRun[] {
  const out: TranscriptRun[] = []
  for (const card of cards) {
    const last = out[out.length - 1]
    if (card.group === 'tool') {
      if (last?.type === 'run') {
        last.cards.push(card)
        if (isErrorCard(card)) last.errors++
      } else {
        out.push({ type: 'run', key: card.key, cards: [card], errors: isErrorCard(card) ? 1 : 0 })
      }
    } else {
      out.push({ type: 'card', card })
    }
  }
  return out
}

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.round(ms)}ms`
  if (ms < 60000) return `${formatNumber(ms / 1000, { digits: 1, fixed: true })}s`
  return `${formatNumber(ms / 60000, { digits: 1, fixed: true })}m`
}

export function formatTokens(n: number): string {
  if (n >= 1e6) return `${formatNumber(n / 1e6, { digits: 1, fixed: true })}M`
  if (n >= 1e3) return `${formatNumber(n / 1e3, { digits: 1, fixed: true })}k`
  return String(n)
}

export function formatUsd(n: number): string {
  return n < 0.01 ? '<$0.01' : dollars(n)
}

export interface CardLocation {
  turnKey: string
  runKey: number | null
  cardKey: number
}

export function locateEvent(
  turns: readonly TranscriptTurn[],
  eventIndex: number,
): CardLocation | null {
  for (const turn of turns) {
    for (const run of toolRuns(turn.cards)) {
      if (run.type !== 'run') continue
      const card = run.cards.find((c) => c.key === eventIndex || c.resultKey === eventIndex)
      if (card) return { turnKey: turn.key, runKey: run.key, cardKey: card.key }
    }
  }
  let found: CardLocation | null = null
  for (const turn of turns) {
    for (const run of toolRuns(turn.cards)) {
      const cards = run.type === 'card' ? [run.card] : run.cards
      for (const card of cards) {
        if (card.key > eventIndex) return found
        found = {
          turnKey: turn.key,
          runKey: run.type === 'run' ? run.key : null,
          cardKey: card.key,
        }
      }
    }
  }
  return found
}

export function errorEventKeys(turns: readonly TranscriptTurn[]): number[] {
  return turns.flatMap((turn) =>
    turn.cards.filter((card) => card.group === 'tool' && isErrorCard(card)).map((card) => card.key),
  )
}

export function prettyPayload(text: string): string {
  try {
    const parsed: unknown = JSON.parse(text)
    return parsed !== null && typeof parsed === 'object' ? JSON.stringify(parsed, null, 2) : text
  } catch {
    return text
  }
}

export function toolLabel(card: ToolCard): string {
  return card.call?.tool_name || card.result?.tool_name || 'tool'
}

export function turnTitle(turn: TranscriptTurn): string {
  return turn.index === 0 ? 'Before the first prompt' : `Turn ${turn.index}`
}

export interface WaterfallRow {
  key: number
  kind: 'user' | 'assistant' | 'tool'
  label: string
  error: boolean
  startMs: number
  durMs: number
}

export interface Waterfall {
  mode: 'timed' | 'sequence'
  totalMs: number
  rows: WaterfallRow[]
}

function rowFor(card: TranscriptCard): Pick<WaterfallRow, 'kind' | 'label'> {
  if (card.group === 'tool') return { kind: 'tool', label: toolLabel(card) }
  return { kind: card.ev.role === 'user' ? 'user' : 'assistant', label: card.ev.role || 'message' }
}

function toolSpan(card: ToolCard, t0: number): [number, number] {
  const callMs = timestamp(card.call?.ts)
  const resMs = timestamp(card.result?.ts)
  const start = (callMs ?? resMs ?? t0) - t0
  if (typeof card.result?.duration_ms === 'number') return [start, card.result.duration_ms]
  return [start, callMs !== null && resMs !== null ? Math.max(0, resMs - callMs) : 0]
}

export function computeWaterfall(cards: readonly TranscriptCard[]): Waterfall {
  const shown = cards.filter((card) => !isInjected(card))
  const times = shown
    .flatMap(cardEvents)
    .map((ev) => timestamp(ev.ts))
    .filter((ms): ms is number => ms !== null)
  const t0 = times.length ? times.reduce((a, b) => Math.min(a, b)) : 0
  const wall = times.length ? times.reduce((a, b) => Math.max(a, b)) - t0 : 0
  if (!(wall > 0)) {
    return {
      mode: 'sequence',
      totalMs: shown.length,
      rows: shown.map((card, i) => ({
        key: card.key,
        ...rowFor(card),
        error: isErrorCard(card),
        startMs: i,
        durMs: 1,
      })),
    }
  }
  let prevEnd = 0
  const rows = shown.map((card): WaterfallRow => {
    const row = rowFor(card)
    let span: [number, number]
    if (card.group === 'tool') {
      span = toolSpan(card, t0)
    } else {
      const at = (timestamp(card.ev.ts) ?? t0) - t0
      const start = row.kind === 'assistant' ? Math.min(prevEnd, at) : at
      span = [start, row.kind === 'assistant' ? Math.max(0, at - start) : 0]
    }
    prevEnd = Math.max(prevEnd, span[0] + span[1])
    return { key: card.key, ...row, error: isErrorCard(card), startMs: span[0], durMs: span[1] }
  })
  const totalMs = rows.reduce((total, r) => Math.max(total, r.startMs + r.durMs), wall)
  return { mode: 'timed', totalMs, rows }
}

export function axisTicks(totalMs: number): number[] {
  return [0, 1, 2, 3, 4].map((i) => Math.round((totalMs * i) / 4))
}

const MAX_CLASSIFY = 262144
export const MAX_TABLE_ROWS = 200
const HEADER_CELL_RE = /^(?=.{1,64}$)[\w#()/%.-]+( [\w#()/%.-]+){0,2}$/
const SENTENCE_END_RE = /[.!?:;]$/

export interface CsvTable {
  header: string[]
  rows: string[][]
  total: number
}

export type PayloadShape =
  | { type: 'json'; value: object }
  | ({ type: 'csv' } & CsvTable)
  | { type: 'text' }

export function parseCsv(text: string, delim: string): string[][] {
  const rows: string[][] = []
  let row: string[] = []
  let field = ''
  let quoted = false
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch !== '"') field += ch
      else if (text[i + 1] === '"') {
        field += '"'
        i++
      } else quoted = false
    } else if (ch === '"' && field === '') {
      quoted = true
    } else if (ch === delim) {
      row.push(field)
      field = ''
    } else if (ch === '\n' || ch === '\r') {
      if (ch === '\r' && text[i + 1] === '\n') i++
      row.push(field)
      field = ''
      rows.push(row)
      row = []
    } else {
      field += ch
    }
  }
  if (field !== '' || row.length) rows.push([...row, field])
  return rows.filter((r) => !(r.length === 1 && r[0] === ''))
}

const isHeaderCell = (cell: string) => {
  const c = cell.trim()
  return HEADER_CELL_RE.test(c) && !SENTENCE_END_RE.test(c)
}

export function detectCsv(text: string): CsvTable | null {
  for (const delim of ['\t', ',']) {
    if (!text.includes(delim)) continue
    const [header, ...body] = parseCsv(text, delim)
    if (!header || body.length === 0 || header.length < 2) continue
    if (!body.every((r) => r.length === header.length)) continue
    if (!header.every(isHeaderCell)) continue
    return { header, rows: body.slice(0, MAX_TABLE_ROWS), total: body.length }
  }
  return null
}

const parseJsonObject = (text: string): object | null => {
  const bracketed =
    (text.startsWith('{') && text.endsWith('}')) || (text.startsWith('[') && text.endsWith(']'))
  if (!bracketed) return null
  try {
    const value: unknown = JSON.parse(text)
    return value !== null && typeof value === 'object' ? value : null
  } catch {
    return null
  }
}

export function classifyPayload(text: string): PayloadShape {
  const t = text.trim()
  if (!t || text.length > MAX_CLASSIFY) return { type: 'text' }
  const value = parseJsonObject(t)
  if (value) return { type: 'json', value }
  const csv = detectCsv(t)
  return csv ? { type: 'csv', ...csv } : { type: 'text' }
}

export function csvCaption(csv: CsvTable): string | undefined {
  return csv.total > csv.rows.length ? `Showing ${csv.rows.length} of ${csv.total} rows` : undefined
}
