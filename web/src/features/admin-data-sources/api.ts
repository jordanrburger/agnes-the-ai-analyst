import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  ChatToolsGrant,
  CollectionRow,
  CreatedCollection,
  ConnectionTables,
  ConnectionTest,
  DataSourcesOverview,
  DocumentReaderRoster,
  DocumentReaderStatus,
  ImportedConnection,
  Group,
  PackageOption,
  Requirement,
  RegisterTableBody,
  RegisteredTable,
  RegistryRow,
  SecretsStatus,
  SemanticCoverage,
  SourceConnection,
  SourceTablesListing,
  SpScope,
  SpScopeBody,
  SpScopeRemoval,
  SpScopes,
  SpTreeLevel,
  SpTreeSearch,
} from './types'
import { syncApi } from '../sync/api'
import { semanticSourcesApi } from '../semantic-sources/api'
import type { draftSettings } from './documentSources'
import type { Confirmations } from './snowflake'
import type { SpGeneratedCertificate } from './sharepoint'
import type { CrawlConfigPatch, FactsConfigPatch } from './spSettings'
import type { ConsolidateBody, SplitApplyBody, splitPlanQuery } from './spLegacy'
import {
  aclSnapshotFrom,
  type AclSnapshot,
  type ConnectionAccessStatus,
  type ConsentCheckReport,
  type MembershipRefreshStarted,
  type PermissionRefreshStarted,
  type PermissionWalkStarted,
} from './spAccess'
import {
  spStatusFrom,
  type SpRunDetail,
  type SpRunOptions,
  type SpRuns,
  type SpStatus,
} from './spOps'

function packageOption(raw: Record<string, unknown>): PackageOption | null {
  const id = typeof raw.id === 'string' ? raw.id : ''
  if (!id) return null
  return { id, name: typeof raw.name === 'string' && raw.name ? raw.name : id }
}

export interface ChatToolsEnabled {
  registered: number
  adminOnly: number
}

function chatToolsEnabled(raw: unknown): ChatToolsEnabled {
  const body = (raw ?? {}) as { tools_registered?: unknown; tools_admin_only?: unknown }
  const num = (v: unknown) => (typeof v === 'number' ? v : 0)
  return { registered: num(body.tools_registered), adminOnly: num(body.tools_admin_only) }
}

function createdId(raw: unknown): string {
  const id = (raw as { id?: unknown } | null)?.id
  if (typeof id !== 'string' || !id)
    throw new Error('The server did not return the new package id.')
  return id
}

export function adminDataSourcesApi(api: ApiClient) {
  return {
    overview: (): Promise<DataSourcesOverview> =>
      unwrap(api.GET('/api/admin/data-sources/overview')),
    connection: (id: string): Promise<SourceConnection> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
        }),
      ),
    connections: (source_type: string): Promise<SourceConnection[]> =>
      unwrap(api.GET('/api/admin/source-connections', { params: { query: { source_type } } })),
    documentReaderFolders: async (connection_id: string) => {
      const connection = await unwrap(
        api.GET('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id }, query: { include_document_reader_folders: true } },
        }),
      )
      return connection.document_reader_folders ?? []
    },
    documentDestinations: async () => {
      const { items } = await unwrap(api.GET('/api/collections'))
      return items
    },
    documentReaderRoster: (connection_id: string, cursor: string): Promise<DocumentReaderRoster> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}/document-readers', {
          params: { path: { connection_id }, query: { cursor, limit: 10 } },
        }),
      ),
    documentReader: (connection_id: string, user_id: string): Promise<DocumentReaderStatus> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}/document-readers/{user_id}', {
          params: { path: { connection_id, user_id } },
        }),
      ),
    saveDocumentReader: (
      connection_id: string,
      user_id: string,
      subject: string,
      credential: Record<string, string>,
    ) =>
      unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}/document-readers/{user_id}', {
          params: { path: { connection_id, user_id } },
          body: { subject, credential },
        }),
      ),
    removeDocumentReader: (connection_id: string, user_id: string) =>
      unwrap(
        api.DELETE('/api/admin/source-connections/{connection_id}/document-readers/{user_id}', {
          params: { path: { connection_id, user_id } },
        }),
      ),
    documentReaderJob: syncApi(api).job,
    refreshDocumentReader: (connection_id: string, user_id: string) =>
      unwrap(
        api.POST(
          '/api/admin/source-connections/{connection_id}/document-readers/{user_id}/verification-jobs',
          { params: { path: { connection_id, user_id } } },
        ),
      ),
    createDocumentDraft: (body: ReturnType<typeof draftSettings>): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            ...body,
            is_default: false,
            seed_from_instance_credentials: false,
            confirm_widen: false,
            confirm_connection_change: false,
          },
        }),
      ),
    createConnection: (name: string, stackUrl: string): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type: 'keboola',
            config: { stack_url: stackUrl },
            is_default: false,
            seed_from_instance_credentials: false,
            confirm_connection_change: false,
            confirm_widen: false,
          },
        }),
      ),
    updateConnection: (
      id: string,
      body: {
        name?: string
        config?: Record<string, unknown>
        enforcement_mode?: string
        is_default?: boolean
      },
      confirm: Partial<Confirmations> = {},
    ): Promise<SourceConnection> =>
      unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
          body: {
            ...body,
            confirm_connection_change: confirm.repoint ?? false,
            confirm_widen: confirm.widen ?? false,
          },
        }),
      ),
    createDefaultConnection: (
      source_type: string,
      name: string,
      config: Record<string, unknown>,
      confirm: Partial<Confirmations> = {},
    ): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type,
            config,
            is_default: true,
            seed_from_instance_credentials: false,
            confirm_connection_change: confirm.repoint ?? false,
            confirm_widen: confirm.widen ?? false,
          },
        }),
      ),
    sourceTables: (source_type: string): Promise<SourceTablesListing> =>
      unwrap(
        api.GET('/api/admin/data-sources/{source_type}/tables', {
          params: { path: { source_type } },
        }),
      ),
    semantic: semanticSourcesApi(api),
    createSharePointConnection: (
      name: string,
      config: Record<string, unknown>,
    ): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type: 'sharepoint',
            config,
            is_default: false,
            seed_from_instance_credentials: false,
            confirm_connection_change: false,
            confirm_widen: false,
          },
        }),
      ),
    createCollectionSyncConnection: (
      sourceType: 'google_drive' | 'confluence_service',
      name: string,
      config: Record<string, unknown>,
    ): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type: sourceType,
            config,
            is_default: false,
            seed_from_instance_credentials: false,
            confirm_connection_change: false,
            confirm_widen: false,
          },
        }),
      ),
    spTree: (
      connection_id: string,
      query: { site_id?: string; drive_id?: string; item_id?: string; with_permissions?: boolean },
    ): Promise<SpTreeLevel> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/tree', {
          params: { path: { connection_id }, query },
        }),
      ),
    spSearch: (
      connection_id: string,
      q: string,
      mode: 'prefix' | 'contains' | 'glob',
      within: { drive_id?: string; item_id?: string } = {},
    ): Promise<SpTreeSearch> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/tree/search', {
          params: { path: { connection_id }, query: { q, mode, ...within } },
        }),
      ),
    spAddSite: async (connection_id: string, site_url: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/manual-sites', {
          params: { path: { connection_id } },
          body: { site_url },
        }),
      )
    },
    spRemoveSite: async (connection_id: string, site_id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/sharepoint/connections/{connection_id}/manual-sites', {
          params: { path: { connection_id }, query: { site_id } },
        }),
      )
    },
    spScopes: (connection_id: string): Promise<SpScopes> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/scopes', {
          params: { path: { connection_id } },
        }),
      ),
    spConfirmScope: (connection_id: string, body: SpScopeBody): Promise<SpScope> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/scopes', {
          params: { path: { connection_id } },
          body,
        }),
      ),
    spRemoveScope: (connection_id: string, source_scope_id: string): Promise<SpScopeRemoval> =>
      unwrap(
        api.DELETE('/api/admin/sharepoint/connections/{connection_id}/scopes', {
          params: { path: { connection_id }, query: { source_scope_id } },
        }),
      ),
    secrets: (): Promise<SecretsStatus> => unwrap(api.GET('/api/admin/datasource-secrets')),
    storeSecret: async (
      id: string,
      value: string,
      kind: 'storage' | 'master' | 'passphrase',
    ): Promise<void> => {
      await unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}/secret', {
          params: { path: { connection_id: id } },
          body: { value, kind },
        }),
      )
    },
    deleteConnection: async (id: string, confirm: Partial<Confirmations> = {}): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/source-connections/{connection_id}', {
          params: {
            path: { connection_id: id },
            query: {
              confirm_connection_change: confirm.repoint ?? false,
              confirm_widen: confirm.widen ?? false,
            },
          },
        }),
      )
    },
    removeSecret: async (id: string, kind: 'storage' | 'master' | 'passphrase'): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/source-connections/{connection_id}/secret', {
          params: { path: { connection_id: id }, query: { kind } },
        }),
      )
    },
    importKeboola: (stackUrl: string, tokenEnv: string | null): Promise<ImportedConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name: 'Keboola',
            source_type: 'keboola',
            config: { stack_url: stackUrl },
            token_env: tokenEnv,
            is_default: false,
            seed_from_instance_credentials: true,
            confirm_connection_change: false,
            confirm_widen: false,
          },
        }),
      ),
    enableChatTools: async (id: string): Promise<ChatToolsEnabled> =>
      chatToolsEnabled(
        await unwrap(
          api.POST('/api/admin/source-connections/{connection_id}/chat-tools', {
            params: { path: { connection_id: id } },
          }),
        ),
      ),
    disableChatTools: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/source-connections/{connection_id}/chat-tools', {
          params: { path: { connection_id: id } },
        }),
      )
    },
    grantChatTools: (sourceId: string, groupId: string): Promise<ChatToolsGrant> =>
      unwrap(
        api.POST('/api/admin/mcp-sources/{source_id}/grants', {
          params: { path: { source_id: sourceId } },
          body: { group_id: groupId },
        }),
      ),
    coverageWarnings: (): Promise<SemanticCoverage> =>
      unwrap(
        api.GET('/api/admin/semantic-layer/coverage', {
          params: { query: { warnings_only: true } },
        }),
      ),
    testConnection: (id: string): Promise<ConnectionTest> =>
      unwrap(
        api.POST('/api/admin/source-connections/{connection_id}/test', {
          params: { path: { connection_id: id } },
        }),
      ),
    collections: async (): Promise<CollectionRow[]> =>
      (await unwrap(api.GET('/api/collections'))).items,
    createCollection: async (name: string): Promise<CreatedCollection> =>
      (await unwrap(api.POST('/api/collections', { body: { name } }))) as CreatedCollection,
    syncCollection: async (connectionId: string, force: boolean): Promise<string | null> => {
      const raw = (await unwrap(
        api.POST('/api/jobs', {
          body: {
            kind: 'document-source-sync',
            payload: { connection_id: connectionId, ...(force ? { force: true } : {}) },
            idempotency_key: `document-source-sync:${connectionId}${force ? ':force' : ''}`,
          },
        }),
      )) as { job?: { id?: unknown } } | null
      return typeof raw?.job?.id === 'string' ? raw.job.id : null
    },
    tables: (id: string): Promise<ConnectionTables> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}/tables', {
          params: { path: { connection_id: id } },
        }),
      ),
    register: async (body: RegisterTableBody): Promise<RegisteredTable> => {
      const result = await api.POST('/api/admin/register-table', { body })
      const kept = result.error as Partial<RegisteredTable> | undefined
      if (
        result.response.status === 500 &&
        kept?.status === 'rebuild_failed' &&
        typeof kept.id === 'string'
      )
        return kept as RegisteredTable
      return unwrap(Promise.resolve(result))
    },
    registry: async (): Promise<RegistryRow[]> =>
      (await unwrap(api.GET('/api/admin/registry'))).tables,
    sync: (tables: string[]) => unwrap(api.POST('/api/sync/trigger', { body: { tables } })),
    packages: async (): Promise<PackageOption[]> =>
      (await unwrap(api.GET('/api/admin/data-packages', { params: { query: { limit: 5000 } } })))
        .map(packageOption)
        .filter((p): p is PackageOption => p !== null)
        .sort((a, b) => a.name.localeCompare(b.name)),
    createPackage: async (name: string, slug: string, description?: string): Promise<string> =>
      createdId(
        await unwrap(
          api.POST('/api/admin/data-packages', {
            body: { name, slug, ...(description ? { description } : {}) },
          }),
        ),
      ),
    addTable: (pkg_id: string, table_id: string) =>
      unwrap(
        api.POST('/api/admin/data-packages/{pkg_id}/tables', {
          params: { path: { pkg_id } },
          body: { table_id },
        }),
      ),
    setAccessPolicy: (table_id: string, sql: string, note: string) =>
      unwrap(
        api.PUT('/api/admin/registry/{table_id}', {
          params: { path: { table_id } },
          body: { access_policy_sql: sql, access_policy_note: note, confirm_widen: false },
        }),
      ),
    enableAccessPolicies: async (): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/server-config', {
          body: {
            sections: { access_policies: { enabled: true } },
            confirm_danger: false,
            confirm_connection_change: false,
            confirm_widen: false,
            acknowledge_subprocessor: false,
          },
        }),
      )
    },
    spStatus: async (id: string): Promise<SpStatus> =>
      spStatusFrom(
        await unwrap(
          api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/status', {
            params: { path: { connection_id: id } },
          }),
        ),
      ),
    spRuns: (id: string): Promise<SpRuns> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/runs', {
          params: { path: { connection_id: id }, query: { limit: 10 } },
        }),
      ),
    spRunDetail: (id: string, runId: string): Promise<SpRunDetail> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/runs/{run_id}', {
          params: { path: { connection_id: id, run_id: runId } },
        }),
      ),
    spExtract: async (id: string, body: SpRunOptions | null): Promise<string | null> => {
      const raw = await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/extract', {
          params: { path: { connection_id: id } },
          body,
        }),
      )
      const job = (raw as { job_id?: unknown } | null)?.job_id
      return typeof job === 'string' ? job : null
    },
    spRetryEmpty: async (id: string): Promise<number | null> => {
      const raw = await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/extraction/retry-empty', {
          params: { path: { connection_id: id } },
        }),
      )
      const n = (raw as { queued_count?: unknown } | null)?.queued_count
      return typeof n === 'number' ? n : null
    },
    spStop: async (id: string): Promise<string | null> => {
      const raw = await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/extraction/stop', {
          params: { path: { connection_id: id } },
        }),
      )
      const note = (raw as { note?: unknown } | null)?.note
      return typeof note === 'string' && note ? note : null
    },
    spCancel: async (runId: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/sharepoint/extraction/runs/{run_id}/cancel', {
          params: { path: { run_id: runId } },
        }),
      )
    },
    spFactsExtract: async (id: string): Promise<string | null> => {
      const raw = await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/facts-extract', {
          params: { path: { connection_id: id } },
        }),
      )
      const job = (raw as { job_id?: unknown } | null)?.job_id
      return typeof job === 'string' ? job : null
    },
    spFactsRereadPreview: async (
      id: string,
    ): Promise<{ documents: number; estimatedCostUsd: number | null }> => {
      try {
        await unwrap(
          api.POST('/api/admin/sharepoint/connections/{connection_id}/facts-extract', {
            params: { path: { connection_id: id } },
            body: { reread: true },
          }),
        )
      } catch (error) {
        const detail = error instanceof ApiError ? (error.detail as Record<string, unknown>) : null
        if (detail?.error === 'facts_reread_confirmation_required') {
          const cost = detail.estimated_cost_usd
          return {
            documents: typeof detail.documents === 'number' ? detail.documents : 0,
            estimatedCostUsd: typeof cost === 'number' ? cost : null,
          }
        }
        throw error
      }
      return { documents: 0, estimatedCostUsd: null }
    },
    spFactsReread: async (id: string, documents: number): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/facts-extract', {
          params: { path: { connection_id: id } },
          body: { reread: true, confirm_documents: documents },
        }),
      )
    },
    spFactsCounts: async (id: string): Promise<{ facts: number | null; edges: number | null }> => {
      const raw = (await unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/facts-graph-counts', {
          params: { path: { connection_id: id } },
        }),
      )) as { facts?: unknown; edges?: unknown } | null
      const n = (v: unknown) => (typeof v === 'number' ? v : null)
      return { facts: n(raw?.facts), edges: n(raw?.edges) }
    },
    spServerCredentials: async (): Promise<{ certificateEnvs: string[] }> => {
      const raw = await unwrap(api.GET('/api/admin/sharepoint/server-credentials'))
      return { certificateEnvs: raw?.certificate_envs ?? [] }
    },
    spCertificate: async (id: string): Promise<{ ok: boolean; reason: string | null }> => {
      const raw = (await unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/certificate', {
          params: { path: { connection_id: id } },
        }),
      )) as { certificate?: unknown; reason?: unknown } | null
      const reason = typeof raw?.reason === 'string' ? raw.reason : null
      return { ok: raw?.certificate != null || reason === 'client_secret_auth', reason }
    },
    spGenerateCertificate: (id: string, replace: boolean): Promise<SpGeneratedCertificate> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/certificate', {
          params: { path: { connection_id: id } },
          body: { replace },
        }),
      ),
    spAclSnapshot: async (id: string, scopes: boolean): Promise<AclSnapshot> =>
      aclSnapshotFrom(
        await unwrap(
          api.GET('/api/admin/sharepoint/connections/{connection_id}/acl-snapshot', {
            params: { path: { connection_id: id }, query: scopes ? { scopes: true } : {} },
          }),
        ),
      ),
    spAclSync: async (id: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/acl-sync', {
          params: { path: { connection_id: id } },
        }),
      )
    },
    spPermissionWalk: (id: string): Promise<PermissionWalkStarted> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/access/walk', {
          params: { path: { connection_id: id } },
        }),
      ),
    spPermissionRefresh: (id: string): Promise<PermissionRefreshStarted> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/access/acl-refresh', {
          params: { path: { connection_id: id } },
        }),
      ),
    spMembershipRefresh: (id: string): Promise<MembershipRefreshStarted> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/access/membership-refresh', {
          params: { path: { connection_id: id } },
        }),
      ),
    spPermissionCheck: (id: string): Promise<ConsentCheckReport> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/access/consent-check', {
          params: { path: { connection_id: id } },
        }),
      ),
    spAccessStatus: (id: string): Promise<ConnectionAccessStatus> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/access', {
          params: { path: { connection_id: id } },
        }),
      ),
    spSetSiteGroupMap: async (id: string, mapping: Record<string, string[]>): Promise<void> => {
      await unwrap(
        api.PATCH('/api/admin/sharepoint/connections/{connection_id}/acl-site-group-map', {
          params: { path: { connection_id: id } },
          body: { mapping },
        }),
      )
    },
    spCrawlConfig: (id: string, body: CrawlConfigPatch): Promise<unknown> =>
      unwrap(
        api.PATCH('/api/admin/sharepoint/connections/{connection_id}/extraction/crawl-config', {
          params: { path: { connection_id: id } },
          body,
        }),
      ),
    spFactsConfig: (id: string, body: FactsConfigPatch): Promise<unknown> =>
      unwrap(
        api.PATCH('/api/admin/sharepoint/connections/{connection_id}/extraction/facts-config', {
          params: { path: { connection_id: id } },
          body,
        }),
      ),
    spExtractionConfig: (id: string): Promise<unknown> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/extraction/config', {
          params: { path: { connection_id: id } },
        }),
      ),
    spRedactionPreview: (text: string, llm: boolean): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/sharepoint/anonymization/preview', {
          body: { text, detector: llm ? 'llm' : 'regex' },
        }),
      ),
    spShardPlan: (id: string, minModified: string): Promise<unknown> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/shard-plan', {
          params: {
            path: { connection_id: id },
            query: minModified ? { min_modified: minModified } : {},
          },
        }),
      ),
    spSplitPlan: (id: string, query: ReturnType<typeof splitPlanQuery>): Promise<unknown> =>
      unwrap(
        api.GET('/api/admin/sharepoint/connections/{connection_id}/split-plan', {
          params: { path: { connection_id: id }, query },
        }),
      ),
    spSplit: (id: string, body: SplitApplyBody): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/splits', {
          params: { path: { connection_id: id } },
          body,
        }),
      ),
    spConsolidate: (id: string, body: ConsolidateBody): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/collections/consolidate', {
          params: { path: { connection_id: id } },
          body,
        }),
      ),
    spMergeSplits: (id: string, name: string, dryRun: boolean): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/sharepoint/connections/{connection_id}/splits/merge', {
          params: { path: { connection_id: id } },
          body: { all_split_siblings: true, target: { name }, dry_run: dryRun },
        }),
      ),
    groups: (): Promise<Group[]> => unwrap(api.GET('/api/admin/groups')),
    createGroup: (name: string): Promise<Group> =>
      unwrap(api.POST('/api/admin/groups', { body: { name, description: null, owned: false } })),
    grant: (pkg_id: string, group_id: string, requirement: Requirement) =>
      unwrap(
        api.POST('/api/admin/grants', {
          body: { group_id, resource_id: pkg_id, resource_type: 'data_package', requirement },
        }),
      ),
  }
}

export type AdminDataSourcesClient = ReturnType<typeof adminDataSourcesApi>
