import type { components } from '../../api/schema'
import { ApiError } from '../../api/errors'
import { formatAbsolute } from '../../patterns/timeFormat'
import { readBootstrap } from '../../bootstrap'
import type { TreeNode, TreePick } from '../../patterns/TreePicker'
import { LEGACY_GPU_PREPARATION, configuredPreparationProfile } from './documentSources'
import { ConnectionSaveError, configOf } from './snowflake'
import type {
  SourceConnection,
  SpScope,
  SpScopeBody,
  SpTreeItem,
  SpTreeLevel,
  SpTreeSearch,
} from './types'
import { pluralWord, pluralize } from '../../patterns/pluralize'

export type SpCredential = 'generate' | 'upload' | 'env' | 'secret'

const SP_CREDENTIALS: readonly { value: SpCredential; label: string }[] = [
  { value: 'generate', label: 'Generate certificate' },
  { value: 'upload', label: 'Upload certificate' },
  { value: 'env', label: 'Server certificate' },
  { value: 'secret', label: 'Client secret' },
]

export function spCredentials(
  serverCertificate: boolean,
): readonly { value: SpCredential; label: string }[] {
  return SP_CREDENTIALS.filter((c) => serverCertificate || c.value !== 'env')
}

export const SP_SEARCH_MODES = [
  { value: 'prefix', label: 'Starts with' },
  { value: 'contains', label: 'Contains' },
  { value: 'glob', label: 'Pattern' },
] as const

export type SpSearchMode = (typeof SP_SEARCH_MODES)[number]['value']

export interface SpForm {
  name: string
  tenantId: string
  clientId: string
  credential: SpCredential
  pem: string
  envName: string
  secret: string
}

export const EMPTY_SP_FORM: SpForm = {
  name: '',
  tenantId: '',
  clientId: '',
  credential: 'generate',
  pem: '',
  envName: '',
  secret: '',
}

export type SpGeneratedCertificate = components['schemas']['GeneratedCertificate']

export function downloadCertificate(filename: string, pem: string): void {
  const url = URL.createObjectURL(new Blob([pem], { type: 'application/x-x509-ca-cert' }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export const SP_NAME_MISSING =
  'Name the connection, so you can find it again when the tenant and client IDs come back.'
export const SP_NAME_TAKEN = 'A connection with this name already exists. Pick another name.'
export const SP_IDS_HALF = 'Fill in both the tenant ID and the client ID, or leave both empty.'
export const SP_IDS_REQUIRED = 'Tenant ID and Client ID are both required.'

export function checkSpCertificateOnly(form: SpForm): string | null {
  if (!form.name.trim()) return SP_NAME_MISSING
  if (Boolean(form.tenantId.trim()) !== Boolean(form.clientId.trim())) return SP_IDS_HALF
  return null
}

export const PEM_ACCEPT = {
  'application/x-pem-file': ['.pem', '.crt', '.cer', '.key'],
  'text/plain': ['.txt', '.pem', '.crt', '.cer', '.key'],
}

export function pemCheck(pem: string): { ok: boolean; text: string } | null {
  const text = pem.trim()
  if (!text) return null
  if (/ENCRYPTED PRIVATE KEY|Proc-Type: 4,ENCRYPTED/.test(text))
    return {
      ok: false,
      text: 'The private key is encrypted — export it unencrypted (PKCS#8) and try again.',
    }
  const cert = /-----BEGIN CERTIFICATE-----/.test(text)
  const key = /-----BEGIN (RSA |EC )?PRIVATE KEY-----/.test(text)
  if (cert && key) return { ok: true, text: 'Certificate and private key found.' }
  if (!cert && !key)
    return {
      ok: false,
      text: 'No PEM blocks found — expected the certificate followed by its private key.',
    }
  return cert
    ? {
        ok: false,
        text: 'Missing the PRIVATE KEY block — pick the key file too (you can select both files at once).',
      }
    : {
        ok: false,
        text: 'Missing the CERTIFICATE block — pick the certificate file too (you can select both files at once).',
      }
}

export const spGeneratesOnly = (form: SpForm): boolean =>
  form.credential === 'generate' && !form.tenantId.trim() && !form.clientId.trim()

export function checkSpForm(form: SpForm): string | null {
  if (form.credential === 'generate' && !form.name.trim()) return SP_NAME_MISSING
  const identity = checkSpIdentity(form)
  if (identity) return identity
  if (form.credential === 'upload') {
    const check = pemCheck(form.pem)
    if (!check) return 'Paste or upload the certificate and its private key.'
    if (!check.ok) return check.text
  }
  if (form.credential === 'secret' && !form.secret.trim()) return 'Paste the client secret.'
  if (form.credential === 'env' && !form.envName.trim())
    return 'Pick the server variable that holds the certificate.'
  return null
}

export interface SpConnectClient {
  createSharePointConnection: (
    name: string,
    config: Record<string, unknown>,
  ) => Promise<SourceConnection>
  storeSecret: (
    id: string,
    value: string,
    kind: 'storage' | 'master' | 'passphrase',
  ) => Promise<void>
  spGenerateCertificate: (id: string, replace: boolean) => Promise<SpGeneratedCertificate>
}

export interface SpConnected {
  id: string
  certificate: SpGeneratedCertificate | null
}

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

function withSpCredential(
  config: Record<string, unknown>,
  form: Pick<SpForm, 'credential' | 'envName'>,
): Record<string, unknown> {
  const rest = Object.fromEntries(
    Object.entries(config).filter(
      ([key]) => key !== 'cert_private_key_env' && key !== 'auth_method',
    ),
  )
  if (form.credential === 'env' && form.envName.trim())
    return { ...rest, cert_private_key_env: form.envName.trim() }
  if (form.credential === 'secret') return { ...rest, auth_method: 'client_secret' }
  return rest
}

export async function connectSharePoint(
  client: SpConnectClient,
  form: SpForm,
): Promise<SpConnected> {
  const tenant = form.tenantId.trim()
  const identity = Object.fromEntries(
    Object.entries({ tenant_id: tenant, client_id: form.clientId.trim() }).filter(([, v]) => v),
  )
  const config = withSpCredential(identity, form)
  let id: string
  try {
    id = (
      await client.createSharePointConnection(form.name.trim() || `SharePoint (${tenant})`, config)
    ).id
  } catch (error) {
    throw new ConnectionSaveError(
      detailOf(error).includes('connection_name_exists')
        ? SP_NAME_TAKEN
        : `Could not save the connection: ${detailOf(error)}`,
    )
  }
  return { id, certificate: await storeSpCredential(client, id, form) }
}

export async function storeSpCredential(
  client: Pick<SpConnectClient, 'storeSecret' | 'spGenerateCertificate'>,
  id: string,
  form: SpForm,
): Promise<SpGeneratedCertificate | null> {
  const value =
    form.credential === 'upload' ? form.pem.trim() : form.credential === 'secret' ? form.secret : ''
  if (form.credential !== 'generate' && !value.trim()) return null
  try {
    if (form.credential === 'generate') return await client.spGenerateCertificate(id, false)
    await client.storeSecret(id, value, 'storage')
    return null
  } catch (error) {
    throw new ConnectionSaveError(
      `The connection was saved, but its credential was not (${detailOf(error)}). Fix it and continue again.`,
      null,
      id,
    )
  }
}

export const hasSpIdentity = (row: SourceConnection | undefined): boolean => {
  const config = configOf(row)
  return Boolean(String(config.tenant_id ?? '').trim() && String(config.client_id ?? '').trim())
}

export function checkSpIdentity(form: Pick<SpForm, 'tenantId' | 'clientId'>): string | null {
  return form.tenantId.trim() && form.clientId.trim() ? null : SP_IDS_REQUIRED
}

export async function completeSpIdentity(
  client: {
    connections: (source_type: string) => Promise<SourceConnection[]>
    updateConnection: (
      id: string,
      body: { config: Record<string, unknown> },
    ) => Promise<SourceConnection>
  },
  id: string,
  form: Pick<SpForm, 'tenantId' | 'clientId'>,
): Promise<void> {
  try {
    const row = (await client.connections('sharepoint')).find((c) => c.id === id)
    if (!row) throw new Error('That connection no longer exists')
    const tenantId = form.tenantId.trim()
    const clientId = form.clientId.trim()
    if (hasSpIdentity(row)) {
      const saved = configOf(row)
      if (
        String(saved.tenant_id).trim() === tenantId &&
        String(saved.client_id).trim() === clientId
      )
        return
      throw new Error('Another admin already saved different IDs for this connection')
    }
    await client.updateConnection(id, {
      config: {
        ...configOf(row),
        tenant_id: tenantId,
        client_id: clientId,
      },
    })
  } catch (error) {
    throw new ConnectionSaveError(
      `Could not save the tenant and client ID: ${detailOf(error)}. Try again, or close the panel and open it again.`,
    )
  }
}

export function treeErrorText(error: unknown): string {
  const detail =
    error instanceof ApiError ? (error.detail as Record<string, unknown> | undefined) : undefined
  const code = typeof detail?.error === 'string' ? detail.error : null
  const message = typeof detail?.message === 'string' ? detail.message : detailOf(error)
  if (code === 'sharepoint_cert_unresolved')
    return /missing required field/.test(message)
      ? message
      : `No certificate configured yet — ${message}`
  if (code === 'sharepoint_site_not_granted') return message
  if (code === 'sharepoint_graph_error') return `SharePoint did not answer: ${message}`
  if (code === 'sharepoint_discovery_forbidden')
    return `This app registration cannot list sites (${message}). Add a site by its URL instead.`
  return `Could not load the folder tree: ${message}`
}

export const isDiscoveryForbidden = (error: unknown) =>
  error instanceof ApiError &&
  (error.detail as Record<string, unknown> | undefined)?.error === 'sharepoint_discovery_forbidden'

export interface SpTreeClient {
  spTree: (
    connectionId: string,
    query: { site_id?: string; drive_id?: string; item_id?: string; with_permissions?: boolean },
  ) => Promise<SpTreeLevel>
}

function siteNode(item: Pick<SpTreeItem, 'id' | 'name'>): TreeNode {
  return { id: item.id, name: item.name || item.id, branch: true }
}

export function manualSitesOf(row: SourceConnection | undefined): SpTreeItem[] {
  const config = row && typeof row.config === 'object' ? row.config : null
  const sites = config?.manual_sites
  if (!Array.isArray(sites)) return []
  return sites.flatMap((s: unknown) => {
    const site = s as { id?: unknown; name?: unknown; web_url?: unknown }
    return typeof site.id === 'string'
      ? [
          {
            id: site.id,
            name: typeof site.name === 'string' ? site.name : site.id,
            web_url: typeof site.web_url === 'string' ? site.web_url : null,
          },
        ]
      : []
  })
}

export async function loadSpLevel(
  client: SpTreeClient,
  connectionId: string,
  trail: readonly TreeNode[],
  extraSites: readonly SpTreeItem[],
): Promise<TreeNode[]> {
  const [site, drive, ...folders] = trail
  if (!site) {
    let listed: SpTreeItem[] = []
    try {
      listed = (await client.spTree(connectionId, {})).items
    } catch (error) {
      if (!isDiscoveryForbidden(error) || extraSites.length === 0) throw error
    }
    const seen = new Set(listed.map((s) => s.id))
    return [...listed, ...extraSites.filter((s) => !seen.has(s.id))].map(siteNode)
  }
  const siteId = site.id
  if (!drive) {
    const level = await client.spTree(connectionId, { site_id: siteId })
    return level.items.map((d) => ({ id: d.id, name: d.name || d.id, branch: true }))
  }
  const driveId = drive.id
  const parent = folders[folders.length - 1]
  const level = await client.spTree(connectionId, {
    site_id: siteId,
    drive_id: driveId,
    ...(parent ? { item_id: parent.id } : {}),
    with_permissions: true,
  })
  return level.items.map((item) => ({
    id: item.id,
    name: item.name || item.id,
    branch: item.is_folder === true,
    selectable: item.is_folder === true,
    meta:
      [
        item.unique_permissions ? 'Unique permissions' : '',
        typeof item.child_count === 'number' && item.is_folder
          ? pluralize(item.child_count, 'item')
          : '',
      ]
        .filter(Boolean)
        .join(' · ') || undefined,
  }))
}

export function searchMatches(result: SpTreeSearch) {
  return result.matches.map((m) => ({
    node: {
      id: m.item_id,
      name: (m.display_path ?? m.item_id).split(' / ').pop() ?? m.item_id,
      selectable: true,
    },
    path: m.display_path ?? m.item_id,
  }))
}

export function searchNotice(result: SpTreeSearch): string | null {
  const parts = [
    result.truncated
      ? `Stopped after ${pluralize(result.visited, 'folder')} visited. ${result.hint ?? ''}`.trim()
      : '',
    result.skipped.length > 0
      ? `${pluralize(result.skipped.length, 'location was', 'locations were')} not accessible to this connection and skipped: ${result.skipped
          .map((s) => s.display_path ?? s.site_name ?? s.scope)
          .join(', ')}.`
      : '',
  ].filter(Boolean)
  return parts.length > 0 ? parts.join(' ') : null
}

export function scopeBody(
  sourceScopeId: string,
  displayPath: string,
  existing: SpScope | undefined,
  patch: Partial<
    Pick<
      SpScopeBody,
      'anonymize' | 'group_ids' | 'min_modified' | 'drive_id' | 'preparation_profile'
    >
  > = {},
): SpScopeBody {
  const profile = configuredPreparationProfile(
    patch.preparation_profile ??
      (existing?.preparation_profile === LEGACY_GPU_PREPARATION
        ? LEGACY_GPU_PREPARATION
        : undefined),
  )
  return {
    source_scope_id: sourceScopeId,
    display_path: displayPath,
    anonymize: patch.anonymize ?? existing?.anonymize ?? false,
    access_mode: existing?.access_mode === 'mirrored' ? 'mirrored' : 'manual',
    include_excluded_subtrees: existing?.include_excluded_subtrees ?? false,
    ...((patch.drive_id ?? existing?.drive_id)
      ? { drive_id: patch.drive_id ?? existing?.drive_id }
      : {}),
    ...(profile ? { preparation_profile: profile.value } : {}),
    ...(patch.group_ids !== undefined ? { group_ids: patch.group_ids } : {}),
    ...('min_modified' in patch
      ? { min_modified: patch.min_modified }
      : existing?.min_modified?.own_value
        ? { min_modified: existing.min_modified.own_value }
        : {}),
  }
}

export function anonymizationText(scope: SpScope): string | undefined {
  if (scope.anonymization_declared) return 'Anonymized'
  return scope.anonymize ? 'Anonymization requested' : undefined
}

export function crawlFilterText(scope: SpScope): string {
  const m = scope.min_modified
  if (m?.source === 'scope') return "This scope's own filter."
  if (m?.source === 'connection' && m.value)
    return `Inherits the connection default: since ${formatAbsolute(m.value, { dateOnly: true })}.`
  return 'No filter — every file in this scope is crawled.'
}

export interface SpTestClient {
  spCertificate: (id: string) => Promise<{ ok: boolean; reason: string | null }>
  spTree: (id: string, query: { site_id?: string }) => Promise<{ items: unknown[] }>
  spScopes: (
    id: string,
  ) => Promise<{ items: { source_scope_id?: string | null; display_path?: string | null }[] }>
}

export interface SpTestResult {
  tone: 'ok' | 'warn' | 'fail'
  text: string
}

function testDetail(error: unknown): { error?: string; message?: string } | null {
  return error instanceof ApiError && error.detail && typeof error.detail === 'object'
    ? (error.detail as { error?: string; message?: string })
    : null
}

const detailText = (error: unknown) => {
  const d = testDetail(error)
  return d?.message || d?.error || (error instanceof Error ? error.message : 'connection failed')
}

export async function testSharePoint(
  client: SpTestClient,
  id: string,
  manualSites: readonly { id?: unknown; name?: unknown; web_url?: unknown }[],
): Promise<SpTestResult> {
  const cert = await client.spCertificate(id)
  if (!cert.ok) return { tone: 'fail', text: cert.reason || 'certificate not configured' }
  try {
    const root = await client.spTree(id, {})
    const n = root.items.length
    return { tone: 'ok', text: `Connected — ${pluralize(n, 'site')} reachable` }
  } catch (error) {
    if (testDetail(error)?.error !== 'sharepoint_discovery_forbidden')
      return { tone: 'fail', text: detailText(error) }
  }
  const sites = new Map<string, string>()
  for (const s of manualSites)
    if (typeof s.id === 'string' && s.id) sites.set(s.id, String(s.name || s.web_url || s.id))
  let scopes
  try {
    scopes = await client.spScopes(id)
  } catch (error) {
    return { tone: 'fail', text: `Could not read saved scopes: ${detailText(error)}` }
  }
  let unchecked = 0
  for (const s of scopes.items) {
    const sid = String(s.source_scope_id ?? '')
    if (!sid.includes(',')) {
      unchecked++
      continue
    }
    if (!sites.has(sid)) sites.set(sid, s.display_path || sid)
  }
  const note = unchecked
    ? ` ${unchecked} folder/library ${pluralWord(unchecked, 'scope')} not checked.`
    : ''
  if (sites.size === 0)
    return {
      tone: 'ok',
      text: `Connected — token authenticated. Site discovery is restricted (Sites.Selected); add a granted site by its URL in Add folders.${note}`,
    }
  const denied: string[] = []
  for (const [sid, name] of sites) {
    try {
      await client.spTree(id, { site_id: sid })
    } catch (error) {
      if (testDetail(error)?.error === 'sharepoint_site_not_granted') {
        denied.push(name)
        continue
      }
      return { tone: 'fail', text: `Checking ${name} failed: ${detailText(error)}` }
    }
  }
  const summary = `${sites.size - denied.length} of ${sites.size} saved ${pluralWord(sites.size, 'site')} reachable`
  if (denied.length === 0)
    return {
      tone: 'ok',
      text: `Connected — ${summary} (Sites.Selected: site discovery restricted).${note}`,
    }
  return {
    tone: 'warn',
    text: `Token authenticated, but ${summary}. No grant on: ${denied.join(', ')}.${note}`,
  }
}

export interface SpLevel {
  trail: readonly TreeNode[]
  folders: readonly TreeNode[]
}

export interface ParentScopeProposal {
  parent: TreePick
  picked: TreePick[]
  folders: number
}

export const MIN_SCOPED_FOLDERS = 3

export function parentScopeProposals(
  levels: ReadonlyMap<string, SpLevel>,
  scopeIds: ReadonlySet<string>,
): ParentScopeProposal[] {
  const out: ParentScopeProposal[] = []
  for (const { trail, folders } of levels.values()) {
    const parentNode = trail[trail.length - 1]
    if (!parentNode || trail.length < 2) continue
    if (trail.some((node) => scopeIds.has(node.id))) continue
    const picked = folders.filter((node) => scopeIds.has(node.id))
    if (picked.length < MIN_SCOPED_FOLDERS || picked.length * 2 < folders.length) continue
    const parentTrail = trail.slice(0, -1)
    out.push({
      parent: { node: parentNode, trail: parentTrail, path: pickPath(parentTrail, parentNode) },
      picked: picked.map((node) => ({ node, trail, path: pickPath(trail, node) })),
      folders: folders.length,
    })
  }
  return out
}

function pickPath(trail: readonly TreeNode[], node: TreeNode): string {
  return [...trail, node].map((n) => n.name).join(' / ')
}

export function parentScopeProposalOn(): boolean {
  try {
    return readBootstrap().switches?.sharepoint_parent_scope_proposal === true
  } catch {
    return false
  }
}
