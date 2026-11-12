import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import type { StartedBy } from './api'

export const STARTED_BY_LABELS: Record<StartedBy, string> = {
  person: 'People',
  automated: 'Automated',
  api: 'API',
}

export function fmtN(value: number | null | undefined): string {
  return value == null ? '—' : formatNumber(value)
}

export function pct(part: number, whole: number): number {
  return whole ? Math.round((part / whole) * 100) : 0
}

export const MIN_RATE_COUNT = 10

export function rateCounts(part: number, whole: number): string {
  return `${fmtN(part)} of ${fmtN(whole)}`
}

export function rateValue(part: number, whole: number): string {
  if (!whole) return '—'
  return whole < MIN_RATE_COUNT ? rateCounts(part, whole) : `${pct(part, whole)}%`
}

export function rateText(part: number, whole: number): string {
  if (!whole) return '—'
  if (whole < MIN_RATE_COUNT) return rateCounts(part, whole)
  return `${pct(part, whole)}% · ${rateCounts(part, whole)}`
}

export function fmtMoney(value: number | null | undefined): string {
  if (!value) return '—'
  return formatUsd(value, value < 1 ? 3 : 2)
}

export function fmtTokens(value: number | null | undefined): string {
  if (!value) return '—'
  if (value >= 1e6) return `${formatNumber(value / 1e6, { digits: 1, fixed: true })}M`
  if (value >= 1e3) return `${Math.round(value / 1e3)}k`
  return String(value)
}

export function fmtDistance(value: number | null | undefined): string {
  return value == null ? '—' : formatNumber(value, { digits: 3, fixed: true })
}

export function humanize(value: string | null | undefined, fallback = 'unclassified'): string {
  return value ? value.replace(/_/g, ' ') : fallback
}

const FAILURE_LABELS: Record<string, string> = {
  capability_gap: 'Beyond what it can do',
  tool_error: 'A tool failed',
  misunderstanding: 'Misunderstood the question',
  incomplete_response: 'Incomplete answer',
  user_abandoned: 'Person stopped replying',
  abrupt_termination: 'Cut off mid-task',
  quality_issue: 'Poor answer',
  context_overflow: 'Conversation grew too long',
  rate_limit_error: 'Hit a usage limit',
  technical_error: 'Platform error',
  other: 'Other',
}

const SIGNAL_SOURCE_LABELS: Record<string, string> = {
  explicit_feedback: 'Feedback from the person',
  external_outcome: 'What happened to the result',
  recorded_error: 'A recorded error',
  abrupt_termination: 'The conversation being cut off',
  long_engaged: 'A long, engaged conversation',
  llm_verdict: "The model's opinion",
}

const SOURCE_LABELS: Record<string, string> = { chat: 'Chat', analyst: 'Analyst' }

function sentence(value: string | null | undefined, fallback: string): string {
  const text = humanize(value, fallback)
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}`
}

export function failureLabel(value: string | null | undefined): string {
  return (value && FAILURE_LABELS[value]) || sentence(value, 'Unclassified')
}

export function sentimentLabel(value: string | null | undefined): string {
  return sentence(value, 'Unclassified')
}

export function signalSourceLabel(value: string | null | undefined): string {
  return (value && SIGNAL_SOURCE_LABELS[value]) || sentence(value, 'Unclassified')
}

export function memorySignalLabel(value: string | null | undefined): string {
  return sentence(value, 'Unclassified')
}

export function sourceLabel(value: string | null | undefined): string {
  return (value && SOURCE_LABELS[value]) || sentence(value, 'Unclassified')
}

export function toolLabel(tool: string | null | undefined): string {
  if (!tool) return '—'
  const [, server, name] = /^mcp__(.+?)__(.+)$/.exec(tool) ?? []
  if (!server || !name) return sentence(tool, '—')
  return server === 'host' ? sentence(name, '—') : `${sentence(name, '—')} (${humanize(server)})`
}

export function placementLabel(row: {
  placement?: string | null
  category_name?: string | null
}): string {
  if (row.placement === 'probe') return 'Probe & test'
  return row.category_name ?? 'Unplaced'
}
