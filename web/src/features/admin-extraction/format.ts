import type { FactsInfo, RunInfo } from './types'

export function fmtAgo(seconds: number | null | undefined): string {
  if (seconds == null) return '—'
  if (seconds < 60) return `${Math.round(seconds)}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  return `${Math.floor(seconds / 3600)}h ago`
}

export function fmtRate(rate: number | null | undefined): string {
  return rate == null ? '—' : rate.toFixed(1)
}

export function fmtNextRun(iso: string | null | undefined): string {
  return iso ? new Date(iso).toLocaleString() : 'not scheduled'
}

export function fmtCost(usd: number | null | undefined, status?: string | null): string {
  if (usd != null) return `$${usd.toFixed(4)}`
  return status === 'unpriced' ? '— (unpriced)' : '—'
}

export function fmtNum(n: number | null | undefined): string {
  return n == null ? '—' : Number(n).toLocaleString()
}

export function fmtBytes(n: number): string {
  if (n <= 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  let v = n
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024
    i++
  }
  return `${i === 0 ? String(v) : v.toFixed(1)} ${units[i]}`
}

export function tokenTotals(
  totals: { input_tokens?: number; output_tokens?: number } | null | undefined,
): string {
  const inTok = totals?.input_tokens || 0
  const outTok = totals?.output_tokens || 0
  return inTok || outTok ? `${inTok.toLocaleString()} / ${outTok.toLocaleString()}` : '—'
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
    parts.push(`${facts.facts_docs_per_hour.toLocaleString()} docs/h`)
  }
  const eta = fmtEta(facts.facts_eta_seconds)
  if (eta != null) parts.push(`ETA ${eta}`)
  return parts.length ? `(${parts.join(', ')})` : ''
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
    const sweptNote =
      swept != null && swept > 0 ? ` (${swept} orphan${swept === 1 ? '' : 's'} swept)` : ''
    return `${done} (0 pending)${sweptNote} ${throughput}`.trim()
  }
  return throughput ? `— ${throughput}` : '—'
}

export function errorText(run: RunInfo | null): string {
  if (!run) return ''
  if (run.error) return run.error
  const disabledReason = run.scan_ocr?.disabled_reason
  return disabledReason ? `OCR: paused — provider refused (${disabledReason})` : ''
}

export function phaseText(run: RunInfo): string {
  const phase = run.phase || 'crawl'
  if (phase === 'planning' && run.planning_progress) {
    const done = run.planning_progress.folders_done || 0
    const total = run.planning_progress.folders_total || 0
    return `planning ${done}/${total} folder${total === 1 ? '' : 's'}`
  }
  return phase
}

export function shardAgeSeconds(checkpointAt: string | null | undefined): number | null {
  if (!checkpointAt) return null
  const then = new Date(checkpointAt).getTime()
  if (Number.isNaN(then)) return null
  return Math.max(0, (Date.now() - then) / 1000)
}
