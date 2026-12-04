import type { components } from '../../api/schema'
import { formatAbsolute } from '../../patterns/timeFormat'
import type { SourceConnection } from './types'
import { pluralize } from '../../patterns/pluralize'

export type SourceCertificate = components['schemas']['SourceCertificate']
export type CrawlConfigPatch = components['schemas']['CrawlConfigPatch']
export type FactsConfigPatch = components['schemas']['FactsConfigPatch']

const rec = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {}
const str = (v: unknown): string | null => (typeof v === 'string' && v ? v : null)
const num = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

export function extractionConfig(connection: SourceConnection | undefined) {
  const extraction = rec(rec(connection?.config).extraction)
  const crawl = rec(extraction.crawl)
  const facts = rec(extraction.facts)
  return {
    schedule: str(crawl.schedule),
    minModified: str(crawl.min_modified)?.slice(0, 10) ?? null,
    facts: {
      retry_mode: str(facts.retry_mode) ?? INSTANCE_DEFAULT,
      transport: str(facts.transport) ?? INSTANCE_DEFAULT,
      provider: str(facts.provider) ?? INSTANCE_DEFAULT,
      vertex_region: str(facts.vertex_region) ?? '',
    },
  }
}

export type ScheduleChoice = 'instance' | 'off' | 'custom'

export function scheduleChoice(schedule: string | null): ScheduleChoice {
  if (!schedule) return 'instance'
  if (schedule === 'off') return 'off'
  return 'custom'
}

export function scheduleValue(choice: ScheduleChoice, custom: string): string | null | Error {
  if (choice === 'instance') return null
  if (choice === 'off') return 'off'
  const value = custom.trim()
  if (!value)
    return new Error(
      "Enter a cadence (e.g. 'every 6h', 'daily 03:00'), or pick a different option.",
    )
  return value
}

export const INSTANCE_DEFAULT = 'default'

export const RETRY_MODES = [
  { value: INSTANCE_DEFAULT, label: 'Instance default' },
  { value: 'off', label: 'Off' },
  { value: 'on_gate_fail', label: 'On gate fail' },
  { value: 'always', label: 'Always' },
]
export const TRANSPORTS = [
  { value: INSTANCE_DEFAULT, label: 'Instance default' },
  { value: 'sync', label: 'Sync' },
  { value: 'batch', label: 'Batch' },
]
export const PROVIDERS = [
  { value: INSTANCE_DEFAULT, label: 'Instance default' },
  { value: 'inherit', label: 'Inherit (ai.provider)' },
  { value: 'anthropic', label: 'Anthropic' },
  { value: 'vertex', label: 'Vertex' },
]

const overrideOf = (value: string) => (value && value !== INSTANCE_DEFAULT ? value : null)

export function factsPolicyBody(form: {
  retry_mode: string
  transport: string
  provider: string
  vertex_region: string | undefined
}): FactsConfigPatch {
  return {
    retry_mode: overrideOf(form.retry_mode),
    transport: overrideOf(form.transport),
    provider: overrideOf(form.provider),
    ...(form.vertex_region === undefined
      ? {}
      : { vertex_region: form.vertex_region.trim() || null }),
  }
}

export function factsPolicyText(raw: unknown): string {
  const body = rec(raw)
  const part = (key: string, label: string) => {
    const field = rec(body[key])
    const value = str(field.value) ?? 'instance default'
    const source = str(field.source)
    return `${label}: ${value}${source ? ` (${source})` : ''}`
  }
  const provider = rec(body.provider)
  const effective = str(provider.effective)
  return [
    part('retry_mode', 'Retry'),
    part('transport', 'Transport'),
    `${part('provider', 'Provider')}${effective ? ` — effective: ${effective}` : ''}`,
    part('vertex_region', 'Vertex region'),
  ].join(' · ')
}

export interface CertificateRow {
  key: string
  label: string
  value: string
  tone?: 'warn' | 'danger'
}

export function certificateRows(cert: SourceCertificate | null | undefined): CertificateRow[] {
  if (!cert) return []
  const secret = cert.auth_method === 'client_secret'
  const where = cert.error
    ? 'not configured'
    : cert.origin === 'env'
      ? `environment variable ${cert.env_name ?? ''}`.trim()
      : cert.origin === 'vault'
        ? 'stored in the vault'
        : (cert.origin ?? 'not configured')
  const set = cert.set_at ? ` · set ${formatAbsolute(cert.set_at)}` : ''
  const rows: CertificateRow[] = [
    {
      key: 'credential',
      label: secret ? 'Client secret' : 'Credential',
      value: `${where}${set}`,
      tone: cert.error ? 'danger' : undefined,
    },
  ]
  if (secret || cert.error) return rows
  if (cert.metadata_reason && !cert.thumbprint_x5t) {
    rows.push({
      key: 'thumbprint',
      label: 'Thumbprint',
      value: cert.metadata_reason === 'no_certificate_configured' ? 'not configured' : 'unreadable',
      tone: 'warn',
    })
    return rows
  }
  if (cert.thumbprint_x5t)
    rows.push({
      key: 'thumbprint',
      label: 'Thumbprint',
      value: cert.thumbprint_sha1_hex ?? cert.thumbprint_x5t,
    })
  if (cert.subject) rows.push({ key: 'subject', label: 'Subject', value: cert.subject })
  if (cert.not_after) {
    const days = cert.expires_in_days ?? 0
    rows.push({
      key: 'expires',
      label: 'Expires',
      value:
        days >= 0
          ? `${formatAbsolute(cert.not_after)} · ${days} days left`
          : `expired ${-days} days ago`,
      tone:
        cert.status === 'expired' ? 'danger' : cert.status === 'expiring_soon' ? 'warn' : undefined,
    })
  }
  return rows
}

export interface ConfigRow {
  key: string
  label: string
  value: string
  origin: string
  locked: string | null
}

const ORIGIN: Record<string, string> = {
  yaml: 'instance.yaml',
  default: 'built-in default',
  builtin: 'built in',
}

export function configRows(raw: unknown): ConfigRow[] {
  const effective = Array.isArray(rec(raw).effective) ? (rec(raw).effective as unknown[]) : []
  return effective.map((entry, i) => {
    const e = rec(entry)
    const origin = str(e.origin)
    const value = e.value
    return {
      key: `${String(e.key ?? 'row')}-${i}`,
      label: String(e.label ?? e.key ?? ''),
      value:
        value === null || value === undefined || value === ''
          ? 'not set'
          : typeof value === 'object'
            ? JSON.stringify(value)
            : String(value),
      origin:
        origin === 'env'
          ? `env ${str(e.env_name) ?? ''}`.trim()
          : (origin && ORIGIN[origin]) || origin || '',
      locked: e.editable === false ? (str(e.lock_reason) ?? 'deploy-time') : null,
    }
  })
}

export interface ScopeConfigRow {
  key: string
  path: string
  text: string
  warn: boolean
}

export function configScopeRows(raw: unknown): ScopeConfigRow[] {
  const scopes = Array.isArray(rec(raw).scopes) ? (rec(raw).scopes as unknown[]) : []
  return scopes.map((entry, i) => {
    const s = rec(entry)
    const anonymize = s.anonymize
      ? `anonymize ✓ requested · ${s.anonymization_declared ? 'declared ✓' : 'not declared'}`
      : 'anonymize —'
    const classes = Array.isArray(s.audience_classes)
      ? (s.audience_classes as unknown[]).map((c) => str(rec(c).name)).filter(Boolean)
      : []
    const parts = [anonymize]
    if (classes.length) parts.push(`audience: ${classes.join(' ▸ ')}`)
    if (s.no_group_warning) parts.push('no group can see this collection')
    return {
      key: String(s.source_scope_id ?? i),
      path: String(s.display_path || s.source_scope_id || ''),
      text: parts.join(' · '),
      warn: s.no_group_warning === true,
    }
  })
}

export interface RedactionResult {
  text: string
  counts: { kind: string; count: number }[]
  footer: string
}

export function redactionResult(raw: unknown): RedactionResult {
  const body = rec(raw)
  const counts = Object.entries(rec(body.counts_by_kind))
    .map(([kind, count]) => ({ kind, count: num(count) }))
    .filter((c) => c.count > 0)
  const usage = rec(body.usage)
  const calls = num(usage.calls)
  const detector = str(body.detector) ?? 'regex'
  const tokens =
    Object.keys(usage).length > 0
      ? `${num(usage.input_tokens)} in / ${num(usage.output_tokens)} out tokens over ${pluralize(calls, 'call')}`
      : 'no tokens spent'
  return {
    text: String(body.redacted_text ?? ''),
    counts,
    footer: `${detector} detector · ${tokens}. Nothing was stored.`,
  }
}

export interface ShardPlanView {
  inline: boolean
  targetDocs: number
  shards: { key: string; label: string; expected: number; units: number }[]
  total: number
  looseFiles: string[]
  errors: string[]
}

export function shardPlan(raw: unknown): ShardPlanView {
  const body = rec(raw)
  const shards = (Array.isArray(body.shards) ? body.shards : []).map((entry, i) => {
    const s = rec(entry)
    return {
      key: String(i),
      label: String(s.label ?? `shard ${i + 1}`),
      expected: num(s.expected),
      units: num(s.targets_count),
    }
  })
  const loose = Array.isArray(body.loose_root_files) ? body.loose_root_files.map(String) : []
  const errors = (Array.isArray(body.scope_errors) ? body.scope_errors : []).map((entry) => {
    const e = rec(entry)
    return `${String(e.scope ?? '')}: ${String(e.error ?? '')}`
  })
  return {
    inline: body.mode === 'inline',
    targetDocs: num(body.target_docs),
    shards,
    total: shards.reduce((sum, s) => sum + s.expected, 0),
    looseFiles: loose,
    errors,
  }
}
