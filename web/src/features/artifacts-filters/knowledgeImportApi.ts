import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export const KNOWLEDGE_IMPORT_KEY = ['knowledge-import'] as const
export const KNOWLEDGE_IMPORT_DETAIL_KEY = ['knowledge-import', 'detail'] as const
export const KNOWLEDGE_IMPORT_REPORT_KEY = ['knowledge-import', 'report'] as const
export const KNOWLEDGE_IMPORT_RUNS_KEY = ['knowledge-import', 'runs'] as const

export type KnowledgeImportRow = components['schemas']['KnowledgeImport']
export type KnowledgeImportSetup = components['schemas']['SetupStatus']
export type KnowledgeImportList = components['schemas']['KnowledgeImportList']
export type TokenConnectBody = components['schemas']['TokenConnect']

export interface InventoryProgress {
  stage?: string | null
  stages?: string[]
  done?: string[]
  not_covered?: Record<string, string>
  forbidden?: Record<string, number>
  stage_counts?: Record<string, { done: number; total: number; open?: boolean }>
  requests?: number
  wait_until?: string | null
  capped?: boolean
  counts?: Record<string, number>
}

export interface ReportStage {
  label: string
  state: 'done' | 'partial' | 'running' | 'pending' | 'not_covered'
  reason?: string
  forbidden?: number
}

export interface ReportSpace {
  id: string
  key: string | null
  name: string | null
  type: string | null
  status: string | null
  pages: number
  archived_pages: number
  attachments: number
  attachment_bytes: number
  read_access: { users: number; groups: number; other: number; group_names: string[] }
  permissions_denied: boolean
}

export interface InventoryReportBody {
  complete: boolean | null
  incomplete_reasons: string[]
  pervasive_forbidden: boolean
  stages: Record<string, ReportStage>
  totals: {
    spaces: number
    pages: number
    folders: number
    whiteboards: number
    databases: number
    embeds: number
    attachments: number
    attachment_bytes: number
    older_attachment_versions: number
  }
  spaces: ReportSpace[]
  spaces_omitted: number
  depth: { max: number }
  age: { bucket: string; label: string; pages: number }[]
  files: {
    over_limit_bytes: number
    over_limit_count: number
    largest: { title: string | null; bytes: number }[]
  }
  authors: { distinct: number; top_five_share_percent: number }
  review_groups: { name: string; spaces: number }[]
  requests: { count: number }
  notes: string[]
}

export interface InventoryReportResponse {
  id: string
  state: string
  error: string | null
  progress: InventoryProgress | null
  report: InventoryReportBody | null
}

export interface ImportRunArtifact {
  id: string
  root_page_id: string
  ordinal: number
  title: string
  role: string
  parent_key: string | null
  position: number
  synthetic: boolean
  state: string
  artifact_id: string | null
  artifact_trashed: boolean
  error: string | null
  notes: Record<string, unknown> | null
}

export interface ImportRunSkipped {
  id: string
  title?: string
  kind: string
  reason: string
  descendants: number
}

export interface PlanTreeEntry {
  key: string
  title: string
  depth: number
  pages: number
  artifacts: number
  spaces: number
}

export interface PlanSummary {
  spaces: number
  artifacts: number
  pages: number
  skipped: number
  tree: PlanTreeEntry[]
}

export interface PlanRefusal {
  code: string
  title?: string
  count?: number
  limit?: number
}

export interface ImportRunResult {
  summary: PlanSummary | null
  refused: PlanRefusal | null
  top_space: { artifact_id: string; title: string } | null
  space: { id: string; key: string; name: string } | null
  strip_macros: boolean
  skipped: ImportRunSkipped[]
  skipped_total: number
  incomplete: Record<string, string>
  notes: string[]
}

export type VerificationStatus = 'ok' | 'missing' | 'different' | 'unverified' | 'excluded'

export interface VerificationItem {
  category: string
  key: string
  status: VerificationStatus
  detail?: string
  title?: string
  page?: string
  changed_since_import?: boolean
}

export interface VerificationResult {
  verdict: 'ready' | 'not_ready'
  coverage: string
  complete: Record<string, boolean>
  incomplete_reasons: Record<string, string[]>
  totals: Record<string, Record<VerificationStatus, number>>
  blocking: number
  changed_since_import: number
  differences: Record<string, VerificationItem[]>
  truncated: Record<string, number>
  notes: string[]
  importer_counters?: Record<string, number | string[]>
  evidence?: { sha256: string; bytes: number; items: number }
}

export function verificationOf(run: ImportRun): VerificationResult | null {
  if (run.mode !== 'verify' || !run.result) return null
  return run.result as unknown as VerificationResult
}

export function evidenceUrl(importId: string, runId: string): string {
  return `/api/knowledge-imports/${encodeURIComponent(importId)}/runs/${encodeURIComponent(runId)}/evidence`
}

export interface ImportRunProgress {
  phase?: string
  detail?: string | null
  total?: number
  completed?: number
  failed?: number
  current?: { ordinal: number; title: string } | null
  requests?: number
  gaps?: string[]
}

export interface ImportRun {
  id: string
  import_id: string
  space_id: string
  mode: 'import' | 'preview' | 'verify'
  bound_plan_id: string | null
  verified_import_run_id?: string | null
  state: string
  phase: string
  error: string | null
  cancel_requested: boolean
  progress: ImportRunProgress | null
  result: ImportRunResult | null
  artifacts: ImportRunArtifact[]
  created_at: string | null
  updated_at: string | null
  finished_at: string | null
}

type RawResult<T> = { data?: T; error?: unknown; response: Response }

interface RawInit {
  params: { path: Record<string, string> }
  body?: unknown
}

interface RawClient {
  GET<T>(path: string, init: RawInit): Promise<RawResult<T>>
  POST<T>(path: string, init: RawInit): Promise<RawResult<T>>
}

const idPath = (id: string) => ({ params: { path: { import_id: id } } })
const runPath = (id: string, runId: string) => ({
  params: { path: { import_id: id, run_id: runId } },
})

export function knowledgeImportApi(client: ApiClient) {
  const raw = client as unknown as RawClient
  return {
    list: (): Promise<KnowledgeImportList> => unwrap(client.GET('/api/knowledge-imports')),
    get: (id: string): Promise<KnowledgeImportRow> =>
      unwrap(client.GET('/api/knowledge-imports/{import_id}', idPath(id) as never)),
    start: (): Promise<components['schemas']['ConnectStart']> =>
      unwrap(client.POST('/api/knowledge-imports')),
    connectToken: (body: TokenConnectBody): Promise<KnowledgeImportRow> =>
      unwrap(client.POST('/api/knowledge-imports/token', { body })),
    close: (id: string): Promise<KnowledgeImportRow> =>
      unwrap(client.POST('/api/knowledge-imports/{import_id}/close', idPath(id) as never)),
    setClientSecret: async (value: string): Promise<void> => {
      await unwrap(
        client.PUT('/api/knowledge-imports/confluence/client-secret', { body: { value } }),
      )
    },
    startInventory: (id: string): Promise<KnowledgeImportRow> =>
      unwrap(
        raw.POST<KnowledgeImportRow>('/api/knowledge-imports/{import_id}/inventory', idPath(id)),
      ),
    cancelInventory: (id: string): Promise<KnowledgeImportRow> =>
      unwrap(raw.POST<KnowledgeImportRow>('/api/knowledge-imports/{import_id}/cancel', idPath(id))),
    startPlan: (id: string, spaceId: string, fresh = false): Promise<ImportRun> =>
      unwrap(
        raw.POST<ImportRun>('/api/knowledge-imports/{import_id}/plans', {
          ...idPath(id),
          body: { space_id: spaceId, fresh },
        }),
      ),
    startRun: (id: string, spaceId: string, planId?: string): Promise<ImportRun> =>
      unwrap(
        raw.POST<ImportRun>('/api/knowledge-imports/{import_id}/runs', {
          ...idPath(id),
          body: planId ? { space_id: spaceId, plan_id: planId } : { space_id: spaceId },
        }),
      ),
    listRuns: (id: string): Promise<{ runs: ImportRun[] }> =>
      unwrap(raw.GET<{ runs: ImportRun[] }>('/api/knowledge-imports/{import_id}/runs', idPath(id))),
    cancelRun: (id: string, runId: string): Promise<ImportRun> =>
      unwrap(
        raw.POST<ImportRun>(
          '/api/knowledge-imports/{import_id}/runs/{run_id}/cancel',
          runPath(id, runId),
        ),
      ),
    startVerification: (id: string, spaceId: string): Promise<ImportRun> =>
      unwrap(
        raw.POST<ImportRun>('/api/knowledge-imports/{import_id}/verifications', {
          ...idPath(id),
          body: { space_id: spaceId },
        }),
      ),
    report: (id: string): Promise<InventoryReportResponse> =>
      unwrap(
        raw.GET<InventoryReportResponse>('/api/knowledge-imports/{import_id}/report', idPath(id)),
      ),
  }
}

export const STAGE_LABELS: Record<string, string> = {
  spaces_current: 'Spaces',
  spaces_archived: 'Archived spaces',
  space_permissions: 'Space permissions',
  groups: 'Group names',
  pages_current: 'Pages',
  pages_archived: 'Archived pages',
  containers: 'Folders, whiteboards, databases and embeds with pages under them',
  attachments_current: 'Attachments',
  attachments_archived: 'Archived attachments',
  attachment_versions: 'Attachment version counts',
}

export const RUNNING_STATES = ['inventory_queued', 'inventory_running']

export function isRunning(row: { state: string } | undefined): boolean {
  return row !== undefined && RUNNING_STATES.includes(row.state)
}

export const ACTIVE_RUN_STATES = ['queued', 'running']

export function isRunActive(run: { state: string } | undefined): boolean {
  return run !== undefined && ACTIVE_RUN_STATES.includes(run.state)
}

export function progressOf(row: KnowledgeImportRow | undefined): InventoryProgress | null {
  return (row?.progress as InventoryProgress | null | undefined) ?? null
}

export const LANDING_MESSAGES: Record<string, string> = {
  connected: 'Confluence is connected.',
  denied: 'Authorization was declined at Atlassian.',
  state_invalid: 'The connect request is invalid or expired. Start again.',
  flow_consumed: 'The connect request was already used or expired. Start again.',
  session_mismatch: 'The connect request does not match your session. Start again.',
  config_changed: 'The OAuth settings changed while you were connecting. Start again.',
  site_not_allowed: 'That Confluence site is not the one this instance may connect to.',
  token_exchange_failed: 'Atlassian refused the authorization. Start again.',
  unreachable: 'Atlassian could not be reached. Try again.',
  import_changed: 'The import changed or was closed while you were connecting. Start again.',
  missing_code: 'Atlassian sent you back without a code. Start again.',
  forbidden: 'Only a signed-in admin can connect Confluence.',
}

export const INVENTORY_ERRORS: Record<string, string> = {
  cancelled: 'The inventory was cancelled. Start it again to continue where it stopped.',
  disabled: 'The Confluence import was switched off while the inventory ran.',
  budget_exhausted:
    'The inventory ran out of its time budget. What it found is kept; start it again to continue.',
  site_not_allowed: 'The connected site is not the allowed Confluence site any more.',
  upstream_error: 'Atlassian kept answering with errors. Start the inventory again later.',
  unreachable: 'Atlassian could not be reached. Start the inventory again later.',
  unauthorized: 'Atlassian refused the credentials. Reconnect Confluence.',
  refresh_failed: 'The Atlassian sign-in could not be renewed. Reconnect Confluence.',
  worker_lost: 'The inventory stopped unexpectedly. Start it again to continue.',
  internal_error: 'The inventory failed. Start it again; if it keeps failing, ask an operator.',
}

export const RUN_ERRORS: Record<string, string> = {
  closed: 'The import was ended or reconnected, so the Space import stopped.',
  budget_exhausted:
    'The Space import ran out of its time budget. Run it again to continue with what is left.',
  upstream_error: 'Atlassian kept answering with errors. Run the import again later.',
  unreachable: 'Atlassian could not be reached. Run the import again later.',
  unauthorized: 'Atlassian refused the credentials. Reconnect Confluence.',
  reconnect_required: 'Atlassian refused the saved sign-in. Reconnect Confluence.',
  refresh_failed: 'The Atlassian sign-in could not be renewed. Reconnect Confluence.',
  worker_lost: 'The Space import stopped unexpectedly. Run it again to continue.',
  space_personal: 'Personal Spaces are not imported.',
  artifacts_trashed:
    'Some artifacts an earlier import of this Space made are in the trash. Restore them, or delete them from the trash for good, and run the import again.',
  site_not_allowed: 'The connected site is not the allowed Confluence site any more.',
  downloads_failing:
    'Confluence refused every file download, so the import stopped. Check the connection and run it again.',
  listing_incomplete: 'Confluence did not return the whole Space, so nothing was imported.',
  confluence_import_disabled: 'The Confluence import was switched off while the Space import ran.',
  artifact_knowledge_spaces_disabled:
    'Artifact knowledge spaces were switched off during the import.',
  artifact_space_reader_disabled: 'The Space reader was switched off during the import.',
  artifacts_failed: 'Some artifacts could not be imported. Run the import again to retry them.',
  source_changed:
    'The Space changed after the plan was checked. Check the plan again before importing.',
  plan_required: 'The import needs a checked plan. Check the plan again.',
  plan_invalid: 'The stored plan is not valid. Check the plan again.',
  too_many_members:
    'A Space in this plan would hold more than 1,000 items, which this import does not handle yet.',
  nothing_to_import: 'Nothing in this Space can be imported.',
  internal_error: 'The Space import failed. Run it again; if it keeps failing, ask an operator.',
}

export const SKIP_REASONS: Record<string, string> = {
  restricted: 'Restricted in Confluence',
  restriction_unknown: 'Its restrictions could not be read',
  ancestor_missing: 'Its parent could not be read',
  unreachable: 'Not reachable from the top of the Space',
  too_large: 'Too large for one artifact',
}

export const ARTIFACT_ERRORS: Record<string, string> = {
  restriction_changed: 'A page became restricted in Confluence while it was read',
  import_vanished: 'The import disappeared before it finished',
  import_conflict: 'An earlier import with the same identity exists',
  incomplete: 'Confluence did not return everything',
  ancestry_changed: 'A page moved in Confluence while it was read',
  ancestry_unreadable: 'A parent of a page could not be read',
  forbidden: 'Confluence refused access',
  not_found: 'Not found in Confluence',
}

export function importErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail
    if (detail && typeof detail === 'object' && 'message' in detail) {
      const message = (detail as { message: unknown }).message
      if (typeof message === 'string' && message) return message
    }
    return error.message
  }
  return error instanceof Error && error.message ? error.message : 'Something went wrong.'
}
