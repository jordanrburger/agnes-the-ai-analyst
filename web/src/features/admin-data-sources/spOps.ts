import { FINISHED_WORD, type StatusTone } from '../../patterns/statusWords'
import type { components } from '../../api/schema'

export type SpRun = components['schemas']['ExtractionRunOut']
export type SpRunDetail = components['schemas']['ExtractionRunDetailOut']
export type SpRuns = components['schemas']['ExtractionRunsResponse']
export type SpRunOptions = components['schemas']['ExtractionRunOptions']

export interface SpStatus {
  running: SpRun | null
  last_completed: SpRun | null
  last_failed: SpRun | null
  runs_total: number
  files_per_min: number | null
  crawl_job: { id?: string; status?: string } | null
  facts_job: { job_id?: string; status?: string; created_at?: string } | null
  facts_jobs: { status?: string }[]
  facts_pending_documents: number | null
  facts_passes_running: number | null
  facts_passes_total: number | null
  facts_docs_per_hour: number | null
  facts_eta_seconds: number | null
  provider_limit: { message?: string; kind?: string } | null
  can_stop: boolean
  failed_items_count: number
  empty_items_count: number
  skipped_unsupported_count: number
  indexed_documents: number | null
  next_run_at: string | null
  as_of: string | null
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const obj = <T>(v: unknown): T | null => (v && typeof v === 'object' ? (v as T) : null)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

export function spStatusFrom(raw: unknown): SpStatus {
  const r = obj<Record<string, unknown>>(raw) ?? {}
  return {
    running: obj<SpRun>(r.running),
    last_completed: obj<SpRun>(r.last_completed),
    last_failed: obj<SpRun>(r.last_failed),
    runs_total: num(r.runs_total) ?? 0,
    files_per_min: num(r.files_per_min),
    crawl_job: obj(r.crawl_job),
    facts_job: obj(r.facts_job),
    facts_jobs: Array.isArray(r.facts_jobs) ? (r.facts_jobs as { status?: string }[]) : [],
    facts_pending_documents: num(r.facts_pending_documents),
    facts_passes_running: num(r.facts_passes_running),
    facts_passes_total: num(r.facts_passes_total),
    facts_docs_per_hour: num(r.facts_docs_per_hour),
    facts_eta_seconds: num(r.facts_eta_seconds),
    provider_limit: obj(r.provider_limit),
    can_stop: r.can_stop !== false,
    failed_items_count: num(r.failed_items_count) ?? 0,
    empty_items_count: num(r.empty_items_count) ?? 0,
    skipped_unsupported_count: num(r.skipped_unsupported_count) ?? 0,
    indexed_documents: num(r.indexed_documents),
    next_run_at: str(r.next_run_at),
    as_of: str(r.as_of),
  }
}

export const STATUS_POLL_RUNNING_MS = 3000
export const STATUS_POLL_IDLE_MS = 30000

export function retryDelay(failures: number): number {
  return Math.min(3000 * 2 ** failures, 60000)
}

const EXTRACTION_UNREADY: Record<string, string> = {
  extraction_disabled:
    'The SharePoint connector is disabled on this instance — set sharepoint.enabled: true in instance.yaml (or AGNES_SHAREPOINT_ENABLED) first.',
  extraction_dependencies_missing:
    "The extraction dependencies are not installed on this instance — install the extra (pip install 'agnes[extraction]') and restart.",
}

export function extractionUnreadyText(reason: string | null | undefined): string {
  return (reason && EXTRACTION_UNREADY[reason]) || 'Extraction is not ready on this instance.'
}

const FACTS_UNREADY: Record<string, string> = {
  'sharepoint.enabled':
    'The SharePoint connector is disabled on this instance — set sharepoint.enabled: true in instance.yaml (or AGNES_SHAREPOINT_ENABLED) first.',
  'extraction.facts.enabled':
    'Node extraction is off — turn on extraction.facts.enabled in /admin/server-config (the cost switch: this pass spends model tokens per document).',
  'graph.enabled': 'The fact graph is off — turn on graph.enabled in /admin/server-config first.',
}

export function factsUnreadyText(switchKey: string | null | undefined): string {
  return (switchKey && FACTS_UNREADY[switchKey]) || 'Node extraction is not ready on this instance.'
}

const STOP_REASON: Record<string, string> = {
  timeout: 'the time limit was reached',
  throttled: 'SharePoint throttled us',
  stopped: 'stopped by an admin',
  cancelled: 'cancelled by an admin',
  abandoned: 'the worker died',
  error: 'an unexpected error',
}

export function stopReasonText(reason: string | null | undefined): string {
  const key = String(reason ?? '')
    .trim()
    .toLowerCase()
  return STOP_REASON[key] ?? reason ?? ''
}

const TRIGGER: Record<string, string> = {
  crawl: 'crawl',
  retry_failed: 'retry of failed documents',
  retry_empty: 'retry of empty documents',
  retry: 'retry of failed and empty documents',
  force_reprocess: 'forced reprocess',
  resync: 'full re-crawl',
}

export function triggerText(trigger: unknown): string {
  return typeof trigger === 'string' ? (TRIGGER[trigger] ?? '') : ''
}

const count = (n: number | null | undefined) => (n ?? 0).toLocaleString()

function etaText(seconds: number | null): string {
  if (seconds === null || seconds <= 0) return ''
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`
  return `${(seconds / 3600).toFixed(1)} h`
}

export function isFactsPhase(run: SpRun): boolean {
  return obj<{ phase?: unknown }>((run as Record<string, unknown>).activity)?.phase === 'facts'
}

export function liveLine(status: SpStatus): string | null {
  const run = status.running as (SpRun & Record<string, unknown>) | null
  if (!run) return null
  if (run.outcome === 'stalled')
    return `Running too long — ${str(run.liveness_note) ?? 'no recent checkpoint'}. The run has not reported progress for longer than the stall threshold. Stop asks it to finish cleanly; Cancel closes it if it does not react.`
  const facts = obj<{ docs_done?: number; docs_total?: number }>(run.facts_progress)
  if (isFactsPhase(run) && facts)
    return `Extracting claims · ${count(facts.docs_done)} of ${count(facts.docs_total)}`
  const done = num(run.files_done) ?? 0
  const expected = num(run.expected_documents)
  const rate = status.files_per_min
  const parts = [
    `Running · ${count(done)}${expected !== null ? ` of ≈ ${count(expected)}` : ''} documents`,
  ]
  if (rate !== null && rate > 0) {
    parts.push(`${rate.toFixed(rate < 10 ? 1 : 0)} documents/min`)
    if (expected !== null && expected > done) {
      const eta = etaText(((expected - done) / rate) * 60)
      if (eta) parts.push(`about ${eta} left`)
    }
  }
  return parts.join(' · ')
}

export function spentUsd(status: SpStatus): number | null {
  const usage = (status.last_completed as Record<string, unknown> | null)?.usage
  if (!usage || typeof usage !== 'object') return null
  let total = 0
  let seen = false
  for (const entry of Object.values(usage as Record<string, unknown>)) {
    const cost = num(obj<Record<string, unknown>>(entry)?.estimated_cost_usd)
    if (cost !== null) {
      total += cost
      seen = true
    }
  }
  return seen ? total : null
}

export type NotIndexedAction = 'retry-failed' | 'retry-empty'

export interface NotIndexedRow {
  key: string
  label: string
  count: number
  action?: { kind: NotIndexedAction; label: string }
}

export function notIndexedRows(status: SpStatus): NotIndexedRow[] {
  const last = (status.running ?? status.last_failed ?? status.last_completed ?? {}) as Record<
    string,
    unknown
  >
  const rows: NotIndexedRow[] = [
    {
      key: 'failed',
      label: 'Failed to convert',
      count: status.failed_items_count,
      action: { kind: 'retry-failed', label: 'Retry failed' },
    },
    {
      key: 'empty',
      label: 'No text after conversion (scans)',
      count: status.empty_items_count,
      action: { kind: 'retry-empty', label: 'Retry with OCR' },
    },
    { key: 'unsupported', label: 'Unsupported file type', count: status.skipped_unsupported_count },
    {
      key: 'doomed',
      label: 'Given up — fails every time',
      count: num(last.skipped_doomed) ?? 0,
      action: { kind: 'retry-failed', label: 'Force one more attempt' },
    },
    { key: 'age', label: 'Older than the since-date', count: num(last.filtered_by_age) ?? 0 },
    { key: 'oversize', label: 'Over the size cap', count: num(last.oversize_files) ?? 0 },
  ]
  return rows.filter((row) => row.count > 0)
}

export function notIndexedTotal(status: SpStatus): number {
  return notIndexedRows(status).reduce((sum, row) => sum + row.count, 0)
}

export interface RunNowForm {
  resync: boolean
  retry_failed: boolean
  retry_empty: boolean
  force_reprocess: boolean
  force_replan: boolean
  concurrency: string
  timeout_s: string
}

export const EMPTY_RUN_NOW: RunNowForm = {
  resync: false,
  retry_failed: false,
  retry_empty: false,
  force_reprocess: false,
  force_replan: false,
  concurrency: '',
  timeout_s: '',
}

export function runNowBody(
  form: RunNowForm,
): { body: SpRunOptions | null; problem: null } | { body: null; problem: string } {
  const out: Record<string, unknown> = {}
  for (const key of [
    'resync',
    'retry_failed',
    'retry_empty',
    'force_reprocess',
    'force_replan',
  ] as const)
    if (form[key]) out[key] = true
  const concurrency = form.concurrency.trim()
  const timeout = form.timeout_s.trim()
  const bad = 'Run options out of range — documents in parallel 1–16, time limit 0–86400 s.'
  if (concurrency) {
    const n = Number(concurrency)
    if (!Number.isInteger(n) || n < 1 || n > 16) return { body: null, problem: bad }
    out.concurrency = n
  }
  if (timeout) {
    const n = Number(timeout)
    if (!Number.isInteger(n) || n < 0 || n > 86400) return { body: null, problem: bad }
    out.timeout_s = n
  }
  return { body: Object.keys(out).length > 0 ? (out as SpRunOptions) : null, problem: null }
}

export function runSummary(run: SpRun): string {
  const r = run as SpRun & Record<string, unknown>
  const parts: string[] = []
  const done = num(r.files_done)
  if (done !== null) parts.push(`${count(done)} documents`)
  const changes = [
    ['new', r.new],
    ['changed', r.changed],
    ['deleted', r.deleted],
  ]
    .filter(([, v]) => (num(v) ?? 0) > 0)
    .map(([k, v]) => `${count(num(v))} ${String(k)}`)
  if (changes.length > 0) parts.push(changes.join(', '))
  const errors = num(r.errors)
  if (errors) parts.push(`${count(errors)} ${errors === 1 ? 'error' : 'errors'}`)
  const skips = num(r.skips_total)
  if (skips) parts.push(`${count(skips)} skipped`)
  const reason = str(r.interrupted_reason)
  if (reason) parts.push(`stopped early — ${stopReasonText(reason)}`)
  if (r.resumable === true) parts.push('the next run resumes')
  return parts.join(' · ')
}

export function runTone(run: SpRun | null): { tone: StatusTone; label?: string } {
  if (!run) return { tone: 'scheduled' }
  switch (run.outcome) {
    case 'running':
      return { tone: 'running' }
    case 'stalled':
      return { tone: 'stuck' }
    case 'failed':
      return { tone: 'failed' }
    case 'interrupted':
    case 'stopped':
    case 'cancelled':
      return { tone: 'stopped' }
    default:
      return (run.files_done ?? 0) === 0
        ? { tone: 'nothing-new' }
        : { tone: 'ready', label: FINISHED_WORD }
  }
}

export function crawlQueued(status: SpStatus): boolean {
  return !status.running && status.crawl_job !== null
}

export function claimExtractionBusy(status: SpStatus): boolean {
  return (
    status.facts_job !== null ||
    status.facts_jobs.some((job) => job.status === 'queued' || job.status === 'running')
  )
}

export function statusVersion(status: SpStatus | undefined): string {
  if (!status) return ''
  const id = (run: SpRun | null) => (run ? `${String(run.id ?? '')}:${run.outcome ?? ''}` : '-')
  return [
    id(status.running),
    id(status.last_completed),
    id(status.last_failed),
    status.crawl_job?.id ?? '-',
    claimExtractionBusy(status) ? 'facts' : '-',
  ].join('|')
}
