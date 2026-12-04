import { durationText } from '../../patterns/moment'
import { FINISHED_WORD, type StatusTone } from '../../patterns/statusWords'
import type { components } from '../../api/schema'
import { pluralWord } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'
import { currentBrand } from '../../brand'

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
  facts_job: {
    id?: string
    job_id?: string
    status?: string
    created_at?: string
    started_at?: string
  } | null
  facts_jobs: { status?: string }[]
  facts_pending_documents: number | null
  facts_older_version_documents: number | null
  facts_stop: { reason?: string; limit?: number | null; documents_left?: number } | null
  facts_pass_skipped: { by?: string } | null
  facts_waiting_for_ontology: boolean
  facts_spend_cap: { status?: string; message?: string } | null
  facts_pass_running: boolean
  facts_passes_running: number | null
  facts_passes_total: number | null
  facts_docs_per_hour: number | null
  facts_eta_seconds: number | null
  provider_limit: { provider?: string; reason?: string } | null
  can_stop: boolean
  failed_items_count: number
  empty_items_count: number
  skipped_unsupported_count: number
  indexed_documents: number | null
  next_run_at: string | null
  content_sync: { synced_at: string | null; drives: number } | null
  as_of: string | null
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const obj = <T>(v: unknown): T | null => (v && typeof v === 'object' ? (v as T) : null)
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)

function contentSyncFrom(raw: unknown): SpStatus['content_sync'] {
  const r = obj<Record<string, unknown>>(raw)
  return r ? { synced_at: str(r.synced_at), drives: num(r.drives) ?? 0 } : null
}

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
    facts_older_version_documents: num(r.facts_older_version_documents),
    facts_stop: obj(r.facts_stop),
    facts_pass_skipped: obj(r.facts_pass_skipped),
    facts_waiting_for_ontology: r.facts_waiting_for_ontology === true,
    facts_spend_cap: obj(r.facts_spend_cap),
    facts_pass_running: r.facts_pass_running === true,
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
    content_sync: contentSyncFrom(r.content_sync),
    as_of: str(r.as_of),
  }
}

const CONTENT_SYNC_STALE_MS = 60 * 60 * 1000

export function contentSyncStale(syncedAt: string | null, now: number = Date.now()): boolean {
  if (!syncedAt) return false
  const at = Date.parse(syncedAt)
  return Number.isFinite(at) && now - at > CONTENT_SYNC_STALE_MS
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
  'extraction.facts.daily_spend_cap_usd':
    'Claim extraction is stopped by the daily spend cap until 00:00 UTC. To go on today, raise it in /admin/server-config.',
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

const count = (n: number | null | undefined) => formatNumber(n ?? 0)

function etaText(seconds: number | null): string {
  if (seconds === null || seconds <= 0) return ''
  if (seconds < 90) return `${Math.round(seconds)} s`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`
  return `${formatNumber(seconds / 3600, { digits: 1, fixed: true })} h`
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
    parts.push(`${formatNumber(rate, { digits: rate < 10 ? 1 : 0, fixed: true })} documents/min`)
    if (expected !== null && expected > done) {
      const eta = etaText(((expected - done) / rate) * 60)
      if (eta) parts.push(`about ${eta} left`)
    }
  }
  return parts.join(' · ')
}

export interface RunClock {
  startedAt: string
  elapsed: string | null
  asOf: string | null
}

export function runClock(status: SpStatus): RunClock | null {
  const run = status.running
  const startedAt = str(run?.started_at)
  if (!run || !startedAt) return null
  const elapsedMs = elapsedSince(num(run.elapsed_s), startedAt, status.as_of)
  return {
    startedAt,
    elapsed: elapsedMs === null ? null : durationText(elapsedMs),
    asOf: str(run.checkpoint_at),
  }
}

function elapsedSince(
  elapsedS: number | null,
  startedAt: string,
  readAt: string | null,
): number | null {
  if (elapsedS !== null) return elapsedS * 1000
  const span = readAt ? Date.parse(readAt) - Date.parse(startedAt) : NaN
  return Number.isFinite(span) && span >= 0 ? span : null
}

export function spentByStage(status: SpStatus): { stage: string; usd: number }[] {
  const usage = (status.last_completed as Record<string, unknown> | null)?.usage
  if (!usage || typeof usage !== 'object') return []
  return Object.entries(usage as Record<string, unknown>)
    .map(([stage, entry]) => ({
      stage,
      usd: num(obj<Record<string, unknown>>(entry)?.estimated_cost_usd),
    }))
    .filter((e): e is { stage: string; usd: number } => e.usd !== null)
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
    ['unchanged', r.unchanged],
    ['renamed', r.renamed],
    ['deleted', r.deleted],
    ['older than the since-date', r.filtered_by_age],
  ]
    .filter(([, v]) => (num(v) ?? 0) > 0)
    .map(([k, v]) => `${count(num(v))} ${String(k)}`)
  if (changes.length > 0) parts.push(changes.join(', '))
  const bytes = str(r.bytes_downloaded_human)
  if (bytes) parts.push(`${bytes} downloaded`)
  if (r.mode === 'sharded' && num(r.shards_total) !== null)
    parts.push(`${num(r.shards_done) ?? 0}/${num(r.shards_total)} shards`)
  const errors = num(r.errors)
  if (errors) parts.push(`${count(errors)} ${pluralWord(errors, 'error')}`)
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

export function factsEta(seconds: number | null): string | null {
  if (seconds === null) return null
  if (seconds < 60) return '<1m'
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  return hours > 0 ? `~${hours}h ${minutes}m` : `~${minutes}m`
}

export function factsLines(
  status: SpStatus,
): { text: string; warn: boolean; settings?: boolean }[] {
  const lines: { text: string; warn: boolean; settings?: boolean }[] = []
  const job = status.facts_job
  if (job) {
    const running = job.status === 'running'
    lines.push({
      text: `Claim extraction pass ${running ? 'running' : 'queued'} · job ${job.id ?? job.job_id ?? ''}`,
      warn: false,
    })
  }
  const spend = status.facts_spend_cap
  if (spend?.message && spend.status !== 'off') {
    const warn = spend.status !== 'under_cap'
    lines.push({ text: spend.message, warn, settings: warn })
  }
  const limit = status.provider_limit
  if (limit) {
    lines.push({
      text: `Paused: provider limit (${limit.provider || 'provider'} — ${limit.reason || ''})`,
      warn: true,
    })
    return lines
  }
  if (status.facts_waiting_for_ontology) {
    lines.push({
      text: 'Claim extraction is waiting for an ontology. Build one on the Ontology page; the next pass then reads the documents.',
      warn: true,
    })
    return lines
  }
  const n = status.facts_pending_documents
  if (status.facts_pass_skipped && n !== null && n > 0) {
    lines.push({
      text: `A claim extraction pass was skipped because a ${status.facts_pass_skipped.by ?? 'pass'} was in flight. ${formatNumber(n)} ${pluralWord(n, 'document')} waiting for the next pass, or run one now.`,
      warn: true,
    })
  }
  if (status.facts_stop && n !== null && n > 0) {
    const perPass = status.facts_stop.limit
    lines.push({
      text: `${formatNumber(n)} ${pluralWord(n, 'document')} left, limit reached${perPass ? ` (${formatNumber(perPass)} per pass)` : ''}. The next pass picks up from here. To read more at once, raise the limit or set it to 0.`,
      warn: true,
      settings: true,
    })
  } else if (n !== null && n > 0) {
    const parts: string[] = []
    if (status.facts_passes_total !== null && status.facts_passes_total > 1)
      parts.push(`${status.facts_passes_running ?? 0}/${status.facts_passes_total} passes running`)
    if (status.facts_docs_per_hour !== null)
      parts.push(`${formatNumber(Math.round(status.facts_docs_per_hour))} documents/h`)
    const eta = factsEta(status.facts_eta_seconds)
    if (eta) parts.push(`ETA ${eta}`)
    lines.push({
      text: `${formatNumber(n)} ${pluralWord(n, 'document')} waiting for claim extraction · ${status.facts_pass_running ? 'continuing' : 'not running'}${parts.length ? ` · ${parts.join(', ')}` : ''}`,
      warn: !status.facts_pass_running,
    })
  } else if (!job) {
    lines.push({ text: '0 documents waiting.', warn: false })
  }
  return lines
}

export interface RunDiagnostics {
  warnings: string[]
  phase: string | null
  current: string | null
  recent: { path: string; outcome: string }[]
}

export function runDiagnostics(run: SpRun | null): RunDiagnostics {
  const r = (run ?? {}) as Record<string, unknown>
  const warnings: string[] = []
  const throttled = num(r.http_429)
  if (throttled) {
    const waited = num(r.throttle_wait_s)
    warnings.push(
      `Throttled — ${formatNumber(throttled)}× HTTP 429${waited ? `, ${Math.round(waited)} s waited` : ''}`,
    )
  }
  const ocr = str(obj<Record<string, unknown>>(r.scan_ocr)?.disabled_reason)
  if (ocr) warnings.push(`OCR paused — provider refused (${ocr})`)
  const activity = obj<Record<string, unknown>>(r.activity)
  const recent = Array.isArray(activity?.recent) ? (activity.recent as unknown[]) : []
  return {
    warnings,
    phase: str(activity?.phase),
    current: str(activity?.current_path),
    recent: recent.slice(0, 5).map((entry) => {
      const e = obj<Record<string, unknown>>(entry) ?? {}
      return { path: str(e.path) ?? '(redacted)', outcome: str(e.outcome) ?? '' }
    }),
  }
}

export interface ShardRow {
  key: string
  label: string
  text: string
  warn: boolean
}

export function shardRows(run: SpRun | null): ShardRow[] {
  const shards = Array.isArray((run as Record<string, unknown> | null)?.shards)
    ? ((run as Record<string, unknown>).shards as unknown[])
    : []
  return shards.map((entry, i) => {
    const s = obj<Record<string, unknown>>(entry) ?? {}
    const expected = num(s.expected)
    const parts = [
      str(s.outcome) ?? 'unknown',
      `${count(num(s.files_done))}/${count(num(s.files_seen))} documents`,
      expected === null ? '≈ ?' : `≈ ${count(expected)}`,
    ]
    if (s.stuck) parts.push('stuck?')
    const error = str(s.error)
    if (error) parts.push(error)
    return {
      key: String(s.index ?? i),
      label: str(s.label) ?? `shard ${String(s.index ?? i + 1)}`,
      text: parts.join(' · '),
      warn: s.stuck === true || error !== null,
    }
  })
}

export interface RunItem {
  path: string
  reason: string
}

export interface RunItemGroup {
  key: string
  heading: string
  items: RunItem[]
  truncated: boolean
}

export function runItemGroups(report: unknown): RunItemGroup[] {
  const r = obj<Record<string, unknown>>(report) ?? {}
  const groups: [string, string][] = [
    ['failed_items', 'Conversion failures — retried by Retry failed'],
    ['skipped_items', 'Skipped — no conversion backend for this file type (not an error)'],
    [
      'skipped_doomed_items',
      'Given up — skipped without a download; re-process every document to retry',
    ],
  ]
  return groups
    .map(([key, heading]) => ({
      key,
      heading,
      items: (Array.isArray(r[key]) ? (r[key] as unknown[]) : []).map((entry) => {
        const e = obj<Record<string, unknown>>(entry) ?? {}
        return {
          path: str(e.path) ?? '(redacted)',
          reason: str(e.reason) ?? str(e.reason_type) ?? '',
        }
      }),
      truncated: r[`${key}_truncated`] === true,
    }))
    .filter((g) => g.items.length > 0)
}

const rejectionReason = (brand: string): Record<string, string> => ({
  verbatim_gate_failed:
    "Quote not found in the document's text — the claim was rejected, nothing was stored. Usually the producer cited text outside the uploaded content (e.g. a filename).",
  quote_not_meaningful:
    'Quote was too short or not a real word or phrase (e.g. a bare file extension or punctuation) — rejected as evidence, even though it was found in the document.',
  unresolved_doc_id:
    "The cited document isn't registered in any collection — upload it or fix the producer's corpus map.",
  ambiguous_cross_collection_doc_id:
    "The document exists in multiple collections and the batch didn't say which — rejected rather than guessed.",
  not_https:
    "The producer sent a source_url that isn't https — dropped rather than stored, so the claim was written but has no citation link. Fix the producer to send an https deep link.",
  no_host:
    'The producer sent a source_url with no host — dropped rather than stored, so the claim was written but has no citation link.',
  too_long:
    'The producer sent a source_url over the length cap — dropped rather than stored, so the claim was written but has no citation link.',
  unparseable: `The producer sent a source_url ${brand} couldn't parse — dropped rather than stored, so the claim was written but has no citation link.`,
})

export const REJECTION_CATEGORIES = [
  ['rejected_quotes', 'Rejected quotes'],
  ['deferred', 'Deferred'],
  ['protocol_errors', 'Protocol errors'],
  ['source_urls_rejected', 'Citation links rejected'],
] as const

export type RejectionCategory = (typeof REJECTION_CATEGORIES)[number][0]

export interface RejectionGroup {
  key: string
  document: string
  count: number
  reason: string
}

export function rejectionGroups(
  rows: readonly {
    doc_id?: string | null
    reason?: string | null
    doc?: { name?: string | null; collection?: string | null } | null
  }[],
): RejectionGroup[] {
  const groups = new Map<string, RejectionGroup>()
  for (const row of rows) {
    const key = `${row.doc_id ?? ''}\u0000${row.reason ?? ''}`
    const existing = groups.get(key)
    if (existing) {
      existing.count += 1
      continue
    }
    const document = row.doc?.name
      ? `${row.doc.name} · ${row.doc.collection || 'not in any collection'}`
      : `${row.doc_id ?? 'unknown document'} — not in any collection`
    groups.set(key, {
      key,
      document,
      count: 1,
      reason: (row.reason && rejectionReason(currentBrand().full)[row.reason]) || row.reason || '',
    })
  }
  return [...groups.values()]
}
