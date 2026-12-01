import type { FactsInfo, RunInfo } from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber, formatUsd } from '../../patterns/numberFormat'

export function fmtRate(rate: number | null | undefined): string {
  return rate == null ? '—' : formatNumber(rate, { digits: 1, fixed: true })
}

export function fmtCost(usd: number | null | undefined, status?: string | null): string {
  if (usd != null) return formatUsd(usd, 4)
  return status === 'unpriced' ? '— (unpriced)' : '—'
}

export function fmtNum(n: number | null | undefined): string {
  return n == null ? '—' : formatNumber(Number(n))
}

export function tokenTotals(
  totals: { input_tokens?: number; output_tokens?: number } | null | undefined,
): string {
  const inTok = totals?.input_tokens || 0
  const outTok = totals?.output_tokens || 0
  return inTok || outTok ? `${formatNumber(inTok)} / ${formatNumber(outTok)}` : '—'
}

function fmtEta(seconds: number | null | undefined): string | null {
  if (seconds == null) return null
  if (seconds < 60) return '<1m'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours > 0 ? `~${hours}h ${minutes}m` : `~${minutes}m`
}

function throughputNote(facts: FactsInfo): string {
  const parts: string[] = []
  if (facts.facts_passes_total != null && facts.facts_passes_total > 1) {
    parts.push(`${facts.facts_passes_running ?? 0}/${facts.facts_passes_total} passes running`)
  }
  if (facts.facts_docs_per_hour != null) {
    parts.push(`${formatNumber(facts.facts_docs_per_hour)} docs/h`)
  }
  const eta = fmtEta(facts.facts_eta_seconds)
  if (eta != null) parts.push(`ETA ${eta}`)
  return parts.length ? `(${parts.join(', ')})` : ''
}

function coverageNote(facts: FactsInfo): string {
  const flagged = facts.coverage_docs_flagged
  if (flagged == null) return ''
  const untied = facts.coverage_rows_untied ?? 0
  return ` (coverage: ${pluralize(flagged, 'doc')} flagged, ${pluralize(untied, 'row')} untied)`
}

export function factsText(facts: FactsInfo | null | undefined): string {
  if (!facts) return '—'
  const done = facts.docs_done
  const throughput = throughputNote(facts)
  if (facts.phase_active) {
    const total = facts.docs_total != null ? facts.docs_total : '?'
    const pending =
      facts.docs_total != null && done != null ? Math.max(facts.docs_total - done, 0) : '?'
    return `${done ?? 0} / ${total} (${pending} pending) ${throughput}`.trim()
  }
  if (done != null) {
    const swept = facts.orphans_swept
    const sweptNote = swept != null && swept > 0 ? ` (${pluralize(swept, 'orphan')} swept)` : ''
    return `${done} (0 pending)${sweptNote}${coverageNote(facts)} ${throughput}`.trim()
  }
  return throughput ? `— ${throughput}` : '—'
}

export function errorText(run: RunInfo | null): string {
  if (!run) return ''
  if (run.error) return run.error
  const disabledReason = run.scan_ocr?.disabled_reason
  if (!disabledReason) return ''
  if (disabledReason === 'daily_spend_cap')
    return 'OCR: paused — daily spend cap reached, use Retry empty after 00:00 UTC'
  if (disabledReason === 'daily_spend_cap_unreadable')
    return 'OCR: paused — daily spend cap cannot be checked'
  return `OCR: paused — provider refused (${disabledReason})`
}

export function phaseText(run: RunInfo): string {
  const phase = run.phase || 'crawl'
  if (phase === 'planning' && run.planning_progress) {
    const done = run.planning_progress.folders_done || 0
    const total = run.planning_progress.folders_total || 0
    return `planning ${done}/${pluralize(total, 'folder')}`
  }
  return phase
}
