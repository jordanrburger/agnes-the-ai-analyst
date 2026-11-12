import type { SessionKpis, SessionRow, SessionSearch, SessionsFilters } from './api'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber, formatPercent, formatUsd } from '../../patterns/numberFormat'

export const WINDOWS = [
  { value: '1440', label: 'Last 24h' },
  { value: '10080', label: 'Last 7d' },
  { value: '43200', label: 'Last 30d' },
  { value: '129600', label: 'Last 90d' },
  { value: '525600', label: 'All time' },
] as const

export function windowLabel(minutes: number): string {
  return WINDOWS.find((w) => w.value === String(minutes))?.label ?? `Last ${minutes} min`
}

export function fmtN(n: number | null | undefined): string {
  return n == null ? '—' : formatNumber(n)
}

export function fmtDuration(s: number | null | undefined): string {
  if (s == null) return '—'
  if (s < 60) return `${Math.round(s)}s`
  if (s < 3600) return `${formatNumber(s / 60, { digits: 1, fixed: true })}m`
  return `${formatNumber(s / 3600, { digits: 1, fixed: true })}h`
}

export function fmtTokens(n: number | null | undefined): string {
  if (n == null) return '—'
  if (n >= 1_000_000) return `${formatNumber(n / 1_000_000, { digits: 1, fixed: true })}M`
  if (n >= 1_000) return `${formatNumber(n / 1_000, { digits: 1, fixed: true })}k`
  return String(n)
}

export function fmtCost(usd: number | null | undefined): string {
  if (usd == null) return '—'
  if (usd === 0) return '$0'
  if (usd < 0.01) return formatUsd(usd, 4)
  if (usd < 100) return formatUsd(usd)
  return formatUsd(usd, 0)
}

const FILTER_LABELS: [keyof SessionsFilters, string][] = [
  ['username', 'user'],
  ['model', 'model'],
  ['source', 'surface'],
  ['outcome', 'outcome'],
  ['review', 'review'],
  ['tag', 'tag'],
  ['rating', 'rating'],
]

function filterParts(f: SessionsFilters): string[] {
  const parts = FILTER_LABELS.filter(([key]) => f[key]).map(([key, label]) => `${label}: ${f[key]}`)
  if (f.only_errors) parts.push('errors only')
  return parts
}

export function describeView(query: Record<string, unknown>): string {
  const parts: string[] = []
  if (query.window != null) parts.push(windowLabel(Number(query.window)))
  for (const [key, label] of FILTER_LABELS)
    if (query[key]) parts.push(`${label}: ${String(query[key])}`)
  if (query.only_errors) parts.push('errors only')
  if (query.q) parts.push(`search: ${String(query.q)}`)
  return parts.length ? parts.join(' · ') : 'no filters'
}

function costPhrase(k: SessionKpis): string {
  if (k.session_coverage === 'none')
    return 'spend unknown (no session in this window has usage recorded yet)'
  if (k.session_coverage === 'partial') return `at least ${fmtCost(k.cost_usd_total)} spent`
  return `${fmtCost(k.cost_usd_total)} spent`
}

export function narrative(k: SessionKpis, f: SessionsFilters, searching: boolean): string {
  const win = windowLabel(f.window).toLowerCase()
  const filters = filterParts(f)
  const suffix =
    (filters.length ? ` · ${filters.join(' · ')}` : '') +
    (searching ? ' · whole window, not the text search' : '')
  if (k.sessions_total === 0) return `No sessions in ${win}${suffix}.`
  return (
    [
      `${pluralize(k.sessions_total, 'session', 'sessions')} in ${win}`,
      pluralize(k.distinct_users, 'user', 'users'),
      `${fmtN(k.error_sessions)} with errors`,
      `tool error rate ${formatPercent(k.tool_error_rate, { digits: 2, fixed: true })}`,
      costPhrase(k),
    ].join(' · ') + suffix
  )
}

const STOP_REASONS: Record<string, string> = {
  candidate_cap: 'too many sessions in this window',
  file_cap: 'the per-search file budget ran out',
  byte_cap: 'the per-search read budget ran out',
  deadline: 'the search ran out of time',
}

export function searchNote(data: SessionSearch): string {
  const s = data.search
  const parts = [
    `${fmtN(s.matched)} ${pluralWord(s.matched, 'session matches', 'sessions match')} “${s.q}”`,
  ]
  if (s.complete) {
    parts.push(`every session in this window was searched (${fmtN(s.candidates)})`)
  } else {
    const reasons = s.stopped.length
      ? s.stopped.map((r) => STOP_REASONS[r] ?? r).join(', ')
      : 'the search stopped early'
    parts.push(
      `${fmtN(s.unsearched)} of ${pluralize(s.candidates, 'session was', 'sessions were')} NOT searched — ${reasons}. Narrow the window or the filters to search the rest`,
    )
  }
  if (s.unreadable > 0)
    parts.push(
      `${pluralize(s.unreadable, 'transcript', 'transcripts')} could not be read — those sessions are unanswered, not empty`,
    )
  parts.push(`${pluralize(s.scanned, 'transcript', 'transcripts')} read`)
  if (s.matched > data.rows.length)
    parts.push(
      `only the first ${fmtN(data.rows.length)} are listed — narrow the filters to see the rest`,
    )
  parts.push('the tiles above cover the whole window')
  return parts.join(' · ')
}

export function tokensTitle(r: SessionRow): string {
  if (r.total_tokens == null) return 'No usage recorded for this session yet.'
  let title = `${fmtN(r.input_tokens)} in · ${fmtN(r.output_tokens)} out · ${fmtN(r.cache_read_tokens)} cache read · ${fmtN(r.cache_creation_tokens)} cache write`
  if (r.subagent_tokens) title += ` · ${fmtN(r.subagent_tokens)} by subagents`
  else if (r.client !== 'codex') title += ' · does not include subagent calls'
  return title
}

export function costTitle(r: SessionRow): string {
  if (r.cost_models && r.cost_models.length > 1)
    return r.cost_models
      .map((m) => `${m.model ?? '?'}: ${fmtCost(m.cost_usd)} (${fmtTokens(m.total_tokens)} tokens)`)
      .join('\n')
  if (r.cost_usd == null) return 'A complete cost is not available for this session.'
  if (r.priced_as == null) return 'Priced at the fallback rate: this model has no price of its own.'
  return `Priced as ${r.priced_as}`
}

export function toolCallsTitle(r: SessionRow): string {
  const calls = r.tool_calls ?? 0
  const mcp = r.mcp_calls ?? 0
  const subagent = r.subagent_dispatches ?? 0
  const breakdown = `${fmtN(mcp)} MCP · ${fmtN(subagent)} subagent`
  if (r.tool_calls_total == null) return `${fmtN(calls)} tool calls · ${breakdown}`
  const native = r.tool_calls_total === calls ? Math.max(calls - mcp - subagent, 0) : calls
  return `${fmtN(native)} native · ${breakdown}`
}
