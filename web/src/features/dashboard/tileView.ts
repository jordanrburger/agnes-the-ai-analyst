import type { components } from '../../api/schema'
import type { MetricChange, MetricStatus, MetricTileState } from '../../patterns/MetricTile'
import { pluralize } from '../../patterns/pluralize'
import { formatMoney, formatNumber, formatPercent } from '../../patterns/numberFormat'
import { periodLabel, type TileFigureData, type TileShape } from '../../patterns/TileFigure'
import { rangeOf } from '../../patterns/TileFigure'

export type QueryResult = components['schemas']['ArtifactQueryResult']

type Row = Record<string, unknown>

const CURRENCIES = new Set([
  'EUR',
  'USD',
  'GBP',
  'CZK',
  'CHF',
  'PLN',
  'SEK',
  'NOK',
  'DKK',
  'JPY',
  'CAD',
  'AUD',
])
const STALE_AFTER_SECONDS = 48 * 60 * 60
const TITLE_MAX = 40

const columnName = (column: unknown): string =>
  typeof column === 'string'
    ? column
    : column && typeof column === 'object' && 'name' in column
      ? String((column as { name: unknown }).name)
      : String(column)

export function rowsOf(result: Pick<QueryResult, 'columns' | 'rows'>): Row[] {
  const names = result.columns.map(columnName)
  return result.rows.map((row) => {
    if (Array.isArray(row)) return Object.fromEntries(names.map((name, i) => [name, row[i]]))
    return row && typeof row === 'object' ? (row as Row) : {}
  })
}

const asNumber = (value: unknown): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))
    return Number(value)
  return null
}

const asText = (value: unknown): string | null =>
  typeof value === 'string' && value.trim() ? value.trim() : null

function valueOf(row: Row): number | null {
  const named = asNumber(row.value)
  if (named !== null) return named
  for (const [key, cell] of Object.entries(row)) {
    if (['previous', 'target', 'period'].includes(key)) continue
    const n = asNumber(cell)
    if (n !== null) return n
  }
  return null
}

export function formatValue(value: number, unit: string | null, fine = false): string {
  const upper = unit?.toUpperCase() ?? ''
  if (CURRENCIES.has(upper)) {
    const large = Math.abs(value) >= 10_000
    return formatMoney(value, upper, { digits: large ? 2 : 0, minDigits: 0, compact: large })
  }
  if (unit === '%')
    return formatPercent(value / 100, {
      digits: fine || !Number.isInteger(value) ? 1 : 0,
      fixed: true,
    })
  const large = Math.abs(value) >= 100_000
  return formatNumber(value, {
    digits: large ? 2 : Number.isInteger(value) ? 0 : 1,
    compact: large,
  })
}

const percentSize = (value: number, base: number) => ({
  amount: Math.abs(((value - base) / Math.abs(base)) * 100),
  unit: '%' as const,
})

const pointsSize = (value: number, base: number) => ({
  amount: Math.abs(value - base),
  unit: 'pt' as const,
})

function percent(value: number, base: number): string {
  const pct = percentSize(value, base).amount
  return formatPercent(pct / 100, { digits: pct < 10 ? 1 : 0, fixed: true })
}

const points = (value: number, base: number) =>
  `${formatNumber(pointsSize(value, base).amount, { digits: 1, fixed: true })} pt`

const SMALL_COUNT = 20

export function changeOf(
  value: number,
  compare: {
    previous: number | null
    target: number | null
    good: string | null
    unit: string | null
    series: boolean
  },
): MetricChange | undefined {
  const base = compare.target ?? compare.previous
  if (base === null) return undefined
  const movement = value > base ? 'up' : value < base ? 'down' : 'flat'
  const tone =
    movement === 'flat' || (compare.good !== 'up' && compare.good !== 'down')
      ? 'neutral'
      : movement === compare.good
        ? 'good'
        : 'bad'
  const share = compare.unit === '%'
  const sign = movement === 'down' ? '−' : '+'
  const shortOf = (figure: string) => (movement === 'flat' ? undefined : `${sign}${figure}`)
  if (compare.target !== null) {
    if (base === 0 && !share) return { movement, tone, text: 'Target is zero', against: 'target' }
    const word = movement === 'up' ? 'over' : movement === 'down' ? 'under' : 'on'
    const figure = share ? points(value, base) : percent(value, base)
    return {
      movement,
      tone,
      text: movement === 'flat' ? 'On target' : `${figure} ${word} target`,
      short: shortOf(figure),
      against: 'target',
      size: share ? pointsSize(value, base) : percentSize(value, base),
    }
  }
  const against = compare.series ? 'vs previous period' : 'vs previous'
  if (share)
    return {
      movement,
      tone,
      text: movement === 'flat' ? `No change ${against}` : `${points(value, base)} ${against}`,
      short: shortOf(points(value, base)),
      size: pointsSize(value, base),
    }
  if (
    base !== 0 &&
    Number.isInteger(value) &&
    Number.isInteger(base) &&
    Math.abs(base) < SMALL_COUNT &&
    !CURRENCIES.has(compare.unit?.toUpperCase() ?? '')
  ) {
    const figure = formatNumber(Math.abs(value - base))
    return {
      movement,
      tone,
      text: movement === 'flat' ? `No change ${against}` : `${sign}${figure} ${against}`,
      short: shortOf(figure),
      size: percentSize(value, base),
    }
  }
  if (base === 0) {
    const diff = value - base
    return {
      movement,
      tone,
      text: `${diff > 0 ? '+' : ''}${formatValue(diff, compare.unit)} ${against}`,
    }
  }
  return {
    movement,
    tone,
    text: movement === 'flat' ? `No change ${against}` : `${percent(value, base)} ${against}`,
    short: shortOf(percent(value, base)),
    size: percentSize(value, base),
  }
}

export function planOf(
  value: number,
  target: number | null,
  unit: string | null,
): string | undefined {
  if (target === null || target === 0) return undefined
  if (unit === '%') {
    const gap = value - target
    if (Math.abs(gap) < 0.05) return 'On target'
    return `${formatNumber(Math.abs(gap), { digits: 1, fixed: true })} pt ${gap > 0 ? 'over' : 'under'} target`
  }
  return `${formatPercent(value / target, { digits: 0, fixed: true })} of target`
}

export function shapeOf({
  series,
  target,
  good,
  unit,
}: {
  series: number[] | undefined
  target: number | null
  good: string | null
  unit: string | null
}): TileShape | undefined {
  if (target !== null && target !== 0 && good !== 'down') return 'goal'
  if (!series || series.length < 2) return undefined
  if (good === 'down') return 'lower'
  if (unit === '%') return 'rate'
  if (CURRENCIES.has(unit?.toUpperCase() ?? '')) return 'money'
  if (series.every((point) => Number.isInteger(point) && point >= 0) && series.length <= 12)
    return 'count'
  return 'trend'
}

function goalText(value: number, target: number, unit: string | null, good: string | null) {
  const share = unit === '%'
  const goal = formatValue(target, unit)
  if (good === 'down') return `Goal: at most ${goal}`
  if (share) return planOf(value, target, unit)?.replace(/ target$/, ` ${goal} goal`)
  return `${formatPercent(value / target, { digits: 0, fixed: true })} of ${goal} goal`
}

function captionOf(
  shape: TileShape,
  values: number[],
  periods: string[] | undefined,
  target: number | null,
  unit: string | null,
): string | undefined {
  const value = values[values.length - 1]
  if (value === undefined) return undefined
  if (shape === 'goal') {
    if (target === null) return undefined
    const gap = target - value
    if (gap <= 0) return 'Goal reached'
    return `${formatValue(gap, unit)} to go`
  }
  if (shape === 'rate') {
    const range = rangeOf(values)
    return range
      ? `Usual range ${formatValue(range.low, unit)}–${formatValue(range.high, unit)}`
      : undefined
  }
  if (shape === 'lower')
    return target === null
      ? 'Lower is better'
      : `Lower is better · goal ${formatValue(target, unit)}`
  return undefined
}

export const calm = (state: MetricTileState, toned = false): MetricTileState =>
  state.kind === 'ready'
    ? {
        ...state,
        count: undefined,
        change: state.change && (toned ? state.change : { ...state.change, tone: 'neutral' }),
      }
    : state

export interface TileView {
  state: MetricTileState
  stale: boolean
  previous?: number | null
}

export function tileView(result: QueryResult, dataMode?: 'shared' | 'viewer'): TileView {
  const stale = (result.stale_seconds ?? 0) > STALE_AFTER_SECONDS
  if (result.error)
    return {
      stale,
      state: {
        kind: 'unavailable',
        title: 'This number couldn’t be loaded',
        message: humanFailure({ text: result.error, dataMode }),
        detail: result.error,
      },
    }
  const rows = rowsOf(result)
  const series = rows.length > 1 && rows.every((row) => 'period' in row)
  const current = series ? rows[rows.length - 1] : rows[0]
  const value = current ? valueOf(current) : null
  if (!current || value === null)
    return {
      stale,
      state: {
        kind: 'unavailable',
        title: 'No number to show',
        message: 'The query returned no numeric value.',
      },
    }
  const unit = asText(current.unit)
  const before = series ? valueOf(rows[rows.length - 2]!) : null
  const own = asNumber(current.previous)
  const previous = series ? (own ?? before) : own
  const change = changeOf(value, {
    previous,
    target: series ? null : asNumber(current.target),
    good: asText(current.good),
    unit,
    series,
  })
  const plotted = series ? rows.filter((row) => valueOf(row) !== null) : []
  const spark = series ? plotted.map((row) => valueOf(row)!) : undefined
  const target = series ? asNumber(current.target) : null
  const plan = planOf(value, target, unit)
  const good = asText(current.good)
  const goalTarget = target ?? (series ? null : asNumber(current.target))
  const shape = shapeOf({ series: spark, target: goalTarget, good, unit })
  const fine = unit === '%' && (spark ?? []).some((point) => !Number.isInteger(point))
  const periodOf = (index: number) => {
    const period = series ? rows[index]?.period : undefined
    return period === undefined || period === null ? undefined : periodLabel(String(period))
  }
  const vs =
    series && change?.short && !change.against && previous === before
      ? periodOf(rows.length - 2)
      : undefined
  const figure: TileFigureData | undefined = shape
    ? {
        shape,
        values: spark ?? [value],
        periods: series ? plotted.map((row) => String(row.period)) : undefined,
        display: (spark ?? [value]).map((point) => formatValue(point, unit, fine)),
        target: goalTarget,
        good: good === 'up' || good === 'down' ? good : null,
        goalText:
          shape === 'goal' && goalTarget !== null
            ? goalText(value, goalTarget, unit, good)
            : undefined,
        caption: captionOf(
          shape,
          spark ?? [value],
          series ? plotted.map((row) => String(row.period)) : undefined,
          goalTarget,
          unit,
        ),
      }
    : undefined
  const onTarget = plan === 'On target'
  const planTone =
    goalTarget === null
      ? undefined
      : onTarget || (good === 'down' ? value <= goalTarget : value >= goalTarget)
        ? ('good' as const)
        : ('bad' as const)
  const planRatio = !planTone || !goalTarget ? undefined : proximity(value, goalTarget)
  return {
    stale,
    previous,
    state: {
      kind: 'ready',
      value: formatValue(value, unit, fine),
      count: {
        to: value,
        format: (n: number) =>
          formatValue(Number.isInteger(value) && !fine ? Math.round(n) : n, unit, fine),
      },
      change,
      vs: vs ? `vs ${vs}` : undefined,
      plan,
      planTone,
      planRatio,
      spark,
      figure,
      note: asText(current.note) ?? undefined,
    },
  }
}

const ACRONYMS = new Set([
  'aov',
  'api',
  'arr',
  'cac',
  'cpa',
  'cpc',
  'crm',
  'csat',
  'ctr',
  'dau',
  'gmv',
  'kpi',
  'ltv',
  'mau',
  'mrr',
  'mtd',
  'nps',
  'qoq',
  'roi',
  'sla',
  'wau',
  'yoy',
  'ytd',
])

const readableWord = (word: string) =>
  ACRONYMS.has(word.toLowerCase()) ? word.toUpperCase() : word

export function tileLabel(queryName: string, description: string | null | undefined): string {
  const short = description?.trim()
  if (short && short.length <= TITLE_MAX) return short
  const words = queryName
    .replace(/[_-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
    .split(' ')
    .map(readableWord)
    .join(' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function givesOneNumber(result: QueryResult): boolean {
  if (result.error) return false
  const rows = rowsOf(result)
  const periods = new Set(rows.map((row) => String(row.period)))
  const series =
    rows.length > 1 && rows.every((row) => 'period' in row) && periods.size === rows.length
  return (rows.length === 1 || series) && tileView(result).state.kind === 'ready'
}

export interface TileBlocked {
  title: string
  message: string
}

const BLOCKED: Record<string, TileBlocked> = {
  code_review_needs_admin: {
    title: 'Waiting for an admin to approve this artifact',
    message: 'Its numbers show once an admin approves the latest version.',
  },
  code_review_pending: {
    title: 'Waiting for the security check',
    message: 'Its numbers show once the automatic check of the latest version passes.',
  },
  code_review_error: {
    title: 'Waiting for the security check',
    message: 'The check could not finish. The artifact’s owner can run it again.',
  },
  code_review_flagged: {
    title: 'Held by the security check',
    message: 'The check flagged the latest version, and the artifact’s owner has been told why.',
  },
  audience_exceeded: {
    title: 'Not available to you yet',
    message:
      'The account that fetches this artifact’s data is not allowed to show it to you. Its owner or an admin can fix that.',
  },
  refresh_quota_exhausted: {
    title: 'Out of refreshes for today',
    message: 'This artifact used up today’s refreshes; it works again tomorrow.',
  },
}

const COULD_NOT_LOAD: TileBlocked = {
  title: 'This number couldn’t be loaded',
  message: 'Open the artifact to see what went wrong.',
}

export function tileBlocked(code: string | undefined): TileBlocked {
  return (code && BLOCKED[code]) || COULD_NOT_LOAD
}

const APPROVAL_CODES = new Set([
  'code_review_needs_admin',
  'code_review_pending',
  'code_review_flagged',
  'code_review_error',
])

export function waitsForApproval(code: string | undefined): boolean {
  return !!code && APPROVAL_CODES.has(code)
}

export function waitingTitle(count: number): string {
  return pluralize(count, 'number is waiting for approval', 'numbers are waiting for approval')
}

export function reviewHref(artifactIds: string[]): string {
  const unique = [...new Set(artifactIds)]
  return unique.length === 1 ? `/artifacts/${encodeURIComponent(unique[0]!)}` : '/artifacts'
}

const NOT_A_NUMBER =
  /conversion error|could not convert|invalid input syntax|cannot cast|could not cast|type mismatch/i
const NO_ANSWER =
  /time(d)? ?out|timeout|did ?n[o’']t answer|unavailable|connection (refused|reset|error)|could not (connect|reach)|failed to fetch|network ?error|bad gateway|gateway/i
const NO_ACCESS = /permission|access denied|forbidden|not allowed|no_access|not authori[sz]ed/i

const NO_CREDENTIAL = /^\s*credential_(missing|expired)\b/

export type FailureCause = 'not_a_number' | 'no_credential' | 'no_access' | 'no_answer' | 'unknown'

interface FailureInput {
  code?: string
  status?: number
  text?: string
  dataMode?: 'shared' | 'viewer'
}

export function failureCause({ code, status, text }: FailureInput): FailureCause {
  const said = `${code ?? ''} ${text ?? ''}`
  if (NO_CREDENTIAL.test(code ?? '') || NO_CREDENTIAL.test(text ?? '')) return 'no_credential'
  if (NOT_A_NUMBER.test(said)) return 'not_a_number'
  if (status === 403 || status === 404 || NO_ACCESS.test(said)) return 'no_access'
  if (
    status === 0 ||
    (status !== undefined && status >= 502 && status <= 504) ||
    NO_ANSWER.test(said)
  )
    return 'no_answer'
  return 'unknown'
}

const FAILURE_TEXT: Record<FailureCause, string> = {
  not_a_number: 'The query returned text where a number was expected',
  no_credential: 'Your account isn’t connected to its data source',
  no_access: 'You no longer have access to this artifact',
  no_answer: 'The data source didn’t answer',
  unknown: 'Something went wrong running this number',
}

const DATA_ACCOUNT_NOT_CONNECTED = 'The account that fetches its data isn’t connected to the source'

export function humanFailure(input: FailureInput): string {
  const cause = failureCause(input)
  if (cause === 'no_credential' && input.dataMode === 'shared') return DATA_ACCOUNT_NOT_CONNECTED
  return FAILURE_TEXT[cause]
}

export type FailureFix = 'retry' | 'fix_query' | 'open' | 'connect' | 'data_account' | 'none'

const OPENS_ARTIFACT = new Set(['audience_exceeded'])

export function failureFix(input: FailureInput): FailureFix {
  if (input.code && OPENS_ARTIFACT.has(input.code)) return 'open'
  if (input.code && BLOCKED[input.code]) return 'none'
  const cause = failureCause(input)
  if (cause === 'no_credential') return input.dataMode === 'shared' ? 'data_account' : 'connect'
  if (cause === 'no_answer' || (cause === 'unknown' && (input.status ?? 0) >= 500)) return 'retry'
  return cause === 'no_access' ? 'none' : 'fix_query'
}

const ERROR_MAX = 400

export function fixPrompt({
  query,
  title,
  error,
}: {
  query: string
  title: string
  error?: string
}): string {
  const said = (error ?? '').replace(/\s+/g, ' ').trim()
  const reason = said
    ? `fails with: ${said.length > ERROR_MAX ? `${said.slice(0, ERROR_MAX)}…` : said}`
    : 'returns no number'
  return `The live number “${query}” in artifact “${title}” ${reason}. Fix the query so it returns a number.`
}

export const CLOSE_TO_TARGET = 0.95

function proximity(value: number, target: number) {
  return 1 - Math.abs(value - target) / Math.abs(target)
}

export function tileStatus(state: MetricTileState, attention: boolean): MetricStatus | undefined {
  if (attention) return { label: 'Needs attention', tone: 'bad' }
  if (state.kind !== 'ready' || !state.planTone) return undefined
  const detail = state.plan?.replace(/ of target$/, '').replace(/ target$/, '')
  if (state.planTone === 'good')
    return { label: 'On target', tone: 'good', detail: detail === 'On' ? undefined : detail }
  return (state.planRatio ?? 0) >= CLOSE_TO_TARGET
    ? { label: 'Close to target', tone: 'warn', detail }
    : { label: 'Off target', tone: 'bad', detail }
}

export const nameKey = (label: string) => label.trim().toLocaleLowerCase()

export function repeatedNames(labels: string[]): Set<string> {
  const seen = new Set<string>()
  const repeated = new Set<string>()
  for (const key of labels.map(nameKey)) (seen.has(key) ? repeated : seen).add(key)
  return repeated
}
