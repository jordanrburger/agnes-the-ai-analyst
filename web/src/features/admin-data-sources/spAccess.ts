import type { components } from '../../api/schema'
import { formatAbsolute } from '../../patterns/timeFormat'
import type { DataSource, SpScope } from './types'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

export type ConnectionAccessStatus = components['schemas']['ConnectionAccessStatus']
export type ConsentCheckReport = components['schemas']['ConsentCheckReport']
export type PermissionWalkStarted = components['schemas']['PermissionWalkStarted']
export type PermissionRefreshStarted = components['schemas']['PermissionRefreshStarted']
export type MembershipRefreshStarted = components['schemas']['MembershipRefreshStarted']

export interface JobOutcome {
  queued: boolean
  text: string
}

export function walkOutcome(r: PermissionWalkStarted): JobOutcome {
  if (r.jobs.length > 0)
    return {
      queued: true,
      text: `Permission Walk queued for ${pluralize(r.jobs.length, 'drive')}.`,
    }
  const sites = r.sites_without_drives
  return {
    queued: false,
    text: `Nothing to walk — no drive found${sites.length ? ` on ${sites.join(', ')}` : ''}.`,
  }
}

export function refreshOutcome(r: PermissionRefreshStarted): JobOutcome {
  const started = r.jobs.filter((job) => job.job_id !== null || job.deduped)
  if (started.length > 0)
    return {
      queued: true,
      text: `Permission Refresh queued for ${pluralize(started.length, 'drive')}.`,
    }
  return {
    queued: false,
    text: 'Nothing to refresh — no drive has had a Permission Walk yet.',
  }
}

export function membershipOutcome(r: MembershipRefreshStarted): JobOutcome {
  if (r.deduped) return { queued: true, text: 'A membership refresh is already running.' }
  if (r.job_id) return { queued: true, text: 'Membership refresh queued.' }
  return { queued: false, text: 'Nothing to refresh — no Membership Snapshots to read.' }
}

export interface AclPrincipal {
  display_name: string
  principal_kind: string
}

export interface AclScope {
  key: string
  path: string
  principals: AclPrincipal[]
}

export interface AclSnapshot {
  entraGroups: number
  siteGroups: number
  orgLinkFolders: number
  scopesCaptured: number
  capturedAt: string | null
  scopes: AclScope[]
}

const num = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v : 0)
const rec = (v: unknown): Record<string, unknown> =>
  v && typeof v === 'object' ? (v as Record<string, unknown>) : {}

export function aclSnapshotFrom(raw: unknown): AclSnapshot {
  const body = rec(raw)
  const agg = rec(body.aggregate)
  const scopes = Array.isArray(body.scopes) ? body.scopes : []
  return {
    entraGroups: num(agg.entra_groups),
    siteGroups: num(agg.site_groups),
    orgLinkFolders: num(agg.folders_with_org_links),
    scopesCaptured: num(agg.scopes_captured),
    capturedAt: typeof agg.captured_at === 'string' ? agg.captured_at : null,
    scopes: scopes.map((s, i) => {
      const scope = rec(s)
      const principals = Array.isArray(scope.principals) ? scope.principals : []
      return {
        key: String(scope.source_scope_id ?? i),
        path: String(scope.display_path || scope.source_scope_id || ''),
        principals: principals.map((p) => {
          const principal = rec(p)
          return {
            display_name: String(principal.display_name ?? ''),
            principal_kind: String(principal.principal_kind ?? ''),
          }
        }),
      }
    }),
  }
}

export function aclSnapshotText(snapshot: AclSnapshot): string | null {
  if (snapshot.scopesCaptured === 0) return null
  return [
    pluralize(snapshot.entraGroups, 'Entra group'),
    pluralize(snapshot.siteGroups, 'site group'),
    `${pluralize(snapshot.orgLinkFolders, 'folder')} with organization links`,
  ].join(' · ')
}

export function sharedWithText(source: DataSource): { text: string; warn: boolean } {
  const fs = source.file_source
  if (!fs || !fs.collections_total) return { text: 'No scopes yet', warn: false }
  if (!fs.groups_matched && !fs.collections_no_group)
    return { text: 'Everyone can search this source', warn: false }
  const names = fs.group_names.length
    ? fs.group_names.join(', ')
    : pluralize(fs.groups_matched, 'group')
  if (fs.collections_no_group)
    return {
      text: `${names} · ${pluralize(fs.collections_no_group, 'folder')} hidden`,
      warn: true,
    }
  return { text: names, warn: false }
}

interface SyncRun {
  at?: string | null
  stale?: boolean
  matched?: number | null
  unmatched?: number | null
}

export function grantsLines(scopes: readonly SpScope[]): string[] {
  const all = scopes as (SpScope & { acl_sync_last_run?: SyncRun | null })[]
  const mirrored = all.filter((s) => s.access_mode === 'mirrored')
  const managed = all.filter((s) => s.access_mode !== 'mirrored')
  const noGroup = managed.filter((s) => s.no_group_warning).length
  const lines: string[] = []
  if (managed.length)
    lines.push(
      `${pluralize(managed.length, 'folder')} you manage${noGroup ? ` · ${noGroup} with no group yet` : ''}`,
    )
  if (mirrored.length) {
    const sync = mirrored.map((s) => s.acl_sync_last_run).find(Boolean)
    const when = sync?.at ? formatAbsolute(sync.at) : 'never synced'
    const match =
      sync && sync.matched != null
        ? ` · ${sync.matched} matched${sync.unmatched ? `, ${sync.unmatched} not` : ''}`
        : ''
    lines.push(
      `Mirrored on ${mirrored.length} of ${pluralize(all.length, 'folder')} · last sync ${when}${match}`,
    )
  }
  return lines
}

const CHECK_LABEL: Record<string, string> = {
  graph_content_read: 'Read content',
  graph_permissions_read: 'Read permissions',
  graph_directory_read: 'Read the directory',
  graph_group_delta: 'Track group changes',
  graph_user_delta: 'Track user changes',
  sharepoint_rest_site_groups: 'Read site groups',
}

export interface CheckRow {
  key: string
  label: string
  value: string
  tone?: 'danger'
}

export function permissionCheckRows(report: ConsentCheckReport): CheckRow[] {
  return report.checks.map((c) => ({
    key: c.check,
    label: CHECK_LABEL[c.check] ?? c.check,
    value:
      c.ok === true
        ? 'Allowed'
        : c.ok === false
          ? `Refused${c.status ? ` (HTTP ${c.status})` : ''}${c.detail ? ` — ${c.detail}` : ''}`
          : `Not checked${c.detail ? ` — ${c.detail}` : ''}`,
    tone: c.ok === false ? 'danger' : undefined,
  }))
}

const when = (v: string | null | undefined) => (v ? formatAbsolute(v) : 'never')

function countsText(obj: unknown): string {
  const parts = Object.entries(rec(obj)).map(
    ([k, v]) => `${k} ${typeof v === 'object' ? JSON.stringify(v) : String(v ?? '')}`,
  )
  return parts.length ? parts.join(', ') : 'none'
}

const TRACKING_PERMISSION: Record<string, string> = {
  groups: 'GroupMember.Read.All',
  users: 'User.Read.All',
}

export interface DocPermissionRow {
  key: string
  label: string
  value: string
  tone?: 'warn' | 'danger'
}

export function documentPermissionRows(body: ConnectionAccessStatus): DocPermissionRow[] {
  const rows: DocPermissionRow[] = []
  for (const d of body.drives) {
    const drive = d as typeof d & Record<string, unknown>
    const sets = rec(drive.acl_sets)
    const bindings = rec(drive.bindings)
    const stats = rec(drive.walk_stats)
    const parts = [
      `walk ${d.walk_state}${d.delta_synced_at ? `, last ${when(d.delta_synced_at)}` : ''}`,
      d.fresh ? 'ready' : 'not ready (no completed walk within the staleness limit)',
      `ACL Sets ok ${num(sets.ok)}, partial ${num(sets.partial)}, last read failed ${num(sets.last_read_failed)}`,
      `documents bound ${num(bindings.verified)}, unverified ${num(bindings.unverified)}`,
    ]
    if (num(stats.seconds)) parts.push(`${num(stats.seconds)} s`)
    if (d.managed) {
      parts.push(
        `generation requested ${d.requested_gen ?? 0}, permissions ${d.completed_gen ?? 0}, content ${d.content_completed_gen ?? 0}`,
        `permissions read ${when(d.acl_read_at)}, content synced ${when(d.content_synced_at)}, content read ${when(d.content_read_at)}`,
        `permission gap since ${d.acl_gap_since ? when(d.acl_gap_since) : 'none'}, reconciled ${when(d.reconciled_at)}`,
      )
      const full = d.last_full_refresh as Record<string, unknown> | null
      if (full)
        parts.push(
          `last full Permission Refresh ${when(String(full.finished_at ?? ''))}: ${num(full.path_sets)} sets on the path of served documents read in ${num(full.path_seconds)} s, ${num(full.permission_reads)} reads in total`,
        )
    }
    if (d.walk_error) parts.push(d.walk_error)
    rows.push({
      key: `drive:${d.drive_id}`,
      label: d.drive_id,
      value: parts.join(' · '),
      tone: d.walk_error ? 'danger' : d.fresh ? undefined : 'warn',
    })
  }
  for (const s of body.not_walked_scopes)
    rows.push({
      key: `scope:${s.id}`,
      label: `${s.id} (${s.kind})`,
      value: 'not ready — never walked',
      tone: 'warn',
    })
  if (rows.length === 0)
    rows.push({
      key: 'no-walk',
      label: 'Permission Walk',
      value: 'No Permission Walk yet — use Read permissions now.',
    })
  const e = body.entries as typeof body.entries & Record<string, unknown>
  const brand = currentBrand().full
  rows.push({
    key: 'ignored',
    label: 'Ignored permission entries',
    value: `${e.ignored_total} (hidden-membership groups ${e.hidden_membership_entries}; other kinds: ${countsText(e.ignored_entries)})`,
  })
  rows.push({
    key: 'org-links',
    label: 'Redeemed organization links',
    value: `${e.redeemed_link_items} item(s) in SharePoint, ${e.redeemed_link_files} document(s) in ${brand}, ${e.redeemed_link_redeemers} redeemer(s) — they grant nothing in ${brand}`,
  })
  rows.push({ key: 'site-groups', label: 'Site groups', value: countsText(body.site_groups) })
  const levels = body.sites.filter((s) => (s.levels_without_open_items ?? []).length > 0)
  rows.push({
    key: 'levels',
    label: 'Custom levels without “Open Items”',
    value: levels.length
      ? `${levels.map((s) => `${s.web_url}: ${(s.levels_without_open_items ?? []).join(', ')}`).join('; ')} — not hidden: SharePoint may report such a level as read, and ${brand} may then let its holders read the content. Discuss how the level is used with the tenant's IT before switching to the Document model.`
      : 'none',
    tone: levels.length ? 'warn' : undefined,
  })
  rows.push({
    key: 'snapshots',
    label: 'Membership Snapshots',
    value: countsText(body.membership_snapshots),
  })
  const tracking = body.membership_change_tracking
  if (tracking) {
    const off = tracking.resources.filter((r) => r.state === 'off')
    const subs = tracking.subscriptions
    const push = subs.length
      ? ` · change notifications on ${subs.map((s) => `${s.resource} until ${when(s.expires_at)}`).join(', ')}`
      : ' · no change notifications (read every 5 min)'
    const detail = off
      .map(
        (r) =>
          ` — ${r.resource} changes are not read: grant ${TRACKING_PERMISSION[r.resource] ?? ''} to the app; next try after ${when(r.consent_denied_until)}`,
      )
      .join('')
    rows.push({
      key: 'tracking',
      label: 'Membership Change Tracking',
      value: `${tracking.state} · last read ${when(tracking.last_ok_at)}${push}${detail}`,
      tone: tracking.state === 'off' ? 'warn' : undefined,
    })
  }
  const files = body.unbound_sharepoint_files
  rows.push({
    key: 'unbound',
    label: 'SharePoint documents with no ACL Binding',
    value: `${files.unbound} (without a source anchor: ${files.unanchored})`,
  })
  const r = body.readiness
  rows.push({
    key: 'readiness',
    label: 'Ready for the Document model',
    value: `classification pending ${r.origin_classification_pending} · every drive walked ${r.drives_walked ? 'yes' : 'no'} · every drive fresh ${r.drives_fresh ? 'yes' : 'no'} · documents hidden until their drive is ready ${r.files_not_ready}`,
  })
  return rows
}

export interface ScopeRow {
  key: string
  path: string
  since: string | null
  collection: { name: string; slug: string } | null
  access: string
  anonymization: string | null
  warn: boolean
}

export function scopeRows(scopes: readonly SpScope[]): ScopeRow[] {
  return (scopes as (SpScope & { acl_sync_last_run?: SyncRun | null })[]).map((s, i) => {
    const mm = s.min_modified
    const since = mm?.value
      ? `since ${formatAbsolute(mm.value)}${mm.source === 'scope' ? '' : ' (default)'}`
      : null
    let access = 'You manage'
    if (s.access_mode === 'mirrored') {
      const sync = s.acl_sync_last_run
      access = !sync?.at
        ? 'Mirrored · never synced'
        : sync.stale
          ? 'Mirrored · stale'
          : 'Mirrored · synced'
    } else if (s.no_group_warning) access = 'No group yet'
    return {
      key: s.source_scope_id ?? String(i),
      path: s.display_path ?? s.source_scope_id ?? '',
      since,
      collection: s.collection ? { name: s.collection.name, slug: s.collection.slug } : null,
      access,
      anonymization: s.anonymization_declared
        ? 'anonymized'
        : s.anonymize
          ? 'anonymization requested — applies on the next crawl'
          : null,
      warn:
        s.no_group_warning || access === 'Mirrored · stale' || access === 'Mirrored · never synced',
    }
  })
}
