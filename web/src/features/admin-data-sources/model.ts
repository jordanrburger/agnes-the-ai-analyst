import type { SourceCardProps, StatusTone, StripFact } from '../../patterns'
import { DOCUMENT_SOURCES, isDocumentSource } from './documentSources'
import { relativeAgo } from '../../patterns/moment'
import { driveStatus, scheduleLabel } from './googleDrive'
import { providerLogo, providerSeed } from './providers'
import { contentSyncStale } from './spOps'
import type { DataSource } from './types'
import { pluralize } from '../../patterns/pluralize'

const KIND: Record<string, string> = {
  keboola: 'Keboola',
  bigquery: 'BigQuery',
  snowflake: 'Snowflake',
  databricks: 'Databricks',
  jira: 'Jira',
  local: 'Files',
  sharepoint: 'SharePoint',
  claude_enterprise: 'Claude Enterprise',
  google_drive: 'Google Drive',
  confluence_service: 'Confluence Cloud',
}

const SYNC_LABEL: Record<string, string> = { jira: 'Webhook', local: 'Freshness' }
const NEVER_SYNCED: Record<string, string> = { jira: 'No events yet', local: 'Never updated' }

export function searchText(s: DataSource): string[] {
  return [s.name, kindLabel(s.source_type), s.subtitle ?? '']
}

export function kindLabel(sourceType: string): string {
  if (isDocumentSource(sourceType)) return DOCUMENT_SOURCES[sourceType].name
  return KIND[sourceType] ?? sourceType
}

const NEXT_REASON = {
  package: 'Reaches nobody',
  share: 'Not shared',
  people: 'Reaches nobody',
} as const

const CERTIFICATE_WORDS: Record<string, string> = {
  ok: 'valid',
  expiring_soon: 'expiring soon',
  awaiting_ids: 'waiting for IDs',
}

export function sourceStatus(s: DataSource): { tone: StatusTone; reason: string } | null {
  if (isDocumentSource(s.source_type)) return null
  if (s.source_type === 'google_drive' || s.source_type === 'confluence_service')
    return driveStatus(s.drive_sync ?? s.confluence_sync)
  if (s.source_type === 'sharepoint') {
    const f = s.file_source
    if (!f) return null
    if (f.certificate_status === 'expired') return { tone: 'failed', reason: 'Certificate expired' }
    if (f.crawl_status === 'failed' && !f.content_sync) return { tone: 'failed', reason: 'Failed' }
    if (f.crawl_status === 'stalled') return { tone: 'stuck', reason: 'Stalled' }
    if (contentSyncStale(f.content_sync?.synced_at ?? null))
      return { tone: 'stuck', reason: 'Stalled' }
    if (f.crawl_status === 'running') return { tone: 'running', reason: 'Running' }
    if (f.collections_no_group > 0 || f.certificate_status === 'expiring_soon')
      return { tone: 'needs-you', reason: 'Needs attention' }
    if (f.content_sync) {
      if (!f.content_sync.synced_at) return { tone: 'scheduled', reason: 'Not synced yet' }
      return { tone: 'ready', reason: 'Up to date' }
    }
    if (!f.crawl_status) return { tone: 'scheduled', reason: 'Never run' }
    if (f.crawl_status !== 'done') return { tone: 'needs-you', reason: 'Last run did not finish' }
    return { tone: 'ready', reason: 'Up to date' }
  }
  if (!s.tables && !s.sync && !s.feeds) return null
  const errors = s.sync?.errors ?? 0
  if (errors) return { tone: 'failed', reason: pluralize(errors, 'failing sync') }
  if (!s.tables?.count && !s.tables?.unlinked) return { tone: 'needs-you', reason: 'No tables yet' }
  const next = s.feeds?.next?.key
  if (next) return { tone: 'needs-you', reason: NEXT_REASON[next] }
  if (!s.tables?.count && !s.feeds?.packages) return { tone: 'needs-you', reason: 'Reaches nobody' }
  return { tone: 'ready', reason: 'Healthy' }
}

function tablesFact(s: DataSource): StripFact {
  const t = s.tables
  if (t?.count) return { label: 'Tables', value: `${t.count} registered` }
  if (t?.unlinked)
    return {
      label: 'Tables',
      value: `${t.unlinked} unlinked`,
      hint: 'These tables predate per-connection tracking; they still sync and are still bundleable.',
    }
  return { label: 'Tables', value: 'No tables yet' }
}

function syncFact(s: DataSource): StripFact {
  if (s.cost)
    return {
      label: 'Cost guard',
      value: `${s.cost.scan} scan · ${s.cost.materialize} materialize`,
      hint: s.cost.title ?? undefined,
    }
  const sync = s.sync
  const label = SYNC_LABEL[s.source_type] ?? 'Sync'
  if (sync?.errors) return { label, value: `${sync.errors} failing`, hint: sync.title ?? undefined }
  if (sync?.last_sync)
    return { label, value: `✓ ${relativeAgo(sync.last_sync)}`, hint: sync.title ?? undefined }
  return { label, value: NEVER_SYNCED[s.source_type] ?? 'Never synced' }
}

function semanticFact(s: DataSource): StripFact | null {
  const sem = s.semantic
  if (!sem) return null
  const value = !sem.token
    ? 'Token not set'
    : sem.metrics || sem.terms
      ? `✓ ${pluralize(sem.metrics, 'metric')} · ${pluralize(sem.terms, 'term')}`
      : 'Nothing imported yet'
  return { label: 'Semantic layer', value }
}

function feedsFact(s: DataSource): StripFact {
  const f = s.feeds
  if (!f?.packages)
    return {
      label: 'Feeds',
      value: '0 packages',
      hint: 'Tables reach analysts only through a data package',
    }
  const reach = f.people === -1 ? 'everyone' : pluralize(f.people, 'person', 'people')
  return { label: 'Feeds', value: `${pluralize(f.packages, 'package')} → ${reach}` }
}

function fileSourceFacts(s: DataSource): StripFact[] {
  const f = s.file_source
  if (!f) return []
  const facts: StripFact[] = [
    f.content_sync
      ? {
          label: 'Last sync',
          value: f.content_sync.synced_at
            ? relativeAgo(f.content_sync.synced_at)
            : 'Not synced yet',
        }
      : { label: 'Last run', value: f.crawl_status ?? 'Never run' },
  ]
  if (f.certificate_status)
    facts.push({
      label: 'Certificate',
      value: CERTIFICATE_WORDS[f.certificate_status] ?? f.certificate_status,
    })
  if (f.collections_no_group)
    facts.push({ label: 'Collections', value: `${f.collections_no_group} shared with nobody` })
  return facts
}

function collectionSyncFacts(s: DataSource): StripFact[] {
  const d = s.drive_sync ?? s.confluence_sync
  if (!d) return []
  const last: StripFact = d.last_error
    ? {
        label: 'Last sync',
        value: d.last_run_at ? `Failed ${relativeAgo(d.last_run_at)}` : 'Failed',
        hint: 'Open the connection for the reason.',
      }
    : {
        label: 'Last sync',
        value: d.last_run_at ? relativeAgo(d.last_run_at) : 'No completed sync yet',
      }
  return [
    last,
    { label: 'Collection', value: d.collection_name ?? 'Not found' },
    { label: 'Sync schedule', value: scheduleLabel(d.schedule), hint: d.schedule },
  ]
}

export function sourcePipeline(s: DataSource): StripFact[] {
  if (isDocumentSource(s.source_type)) return []
  if (s.source_type === 'google_drive' || s.source_type === 'confluence_service')
    return collectionSyncFacts(s)
  if (s.source_type === 'sharepoint') return fileSourceFacts(s)
  const semantic = semanticFact(s)
  return [tablesFact(s), syncFact(s), ...(semantic ? [semantic] : []), feedsFact(s)]
}

/** Maps one overview row onto the `SourceCard` pattern. */
export function sourceCardProps(s: DataSource): SourceCardProps {
  const status = sourceStatus(s)
  const next = isDocumentSource(s.source_type) ? undefined : s.feeds?.next
  return {
    name: s.name,
    href: `/admin/data-sources?source=${encodeURIComponent(s.id)}`,
    kind: kindLabel(s.source_type),
    detail:
      [s.subtitle, !s.derived && s.is_default ? 'default' : null].filter(Boolean).join(' · ') ||
      null,
    logo: { src: providerLogo(s.source_type), seed: providerSeed(s.source_type) },
    status: status?.tone,
    reason: status?.reason,
    pipeline: sourcePipeline(s),
    next: next
      ? {
          text: next.text,
          cta: next.cta,
          href: next.href,
          verify:
            next.verify_cta && next.verify_href
              ? { label: next.verify_cta, href: next.verify_href }
              : undefined,
        }
      : undefined,
  }
}
