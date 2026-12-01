import type { ApiClient } from '../../api/client'
import { ApiError, errorDetail, fieldErrors, rawDetail, unwrap } from '../../api/errors'
import type {
  AppSignals,
  BroadShareConfirmation,
  DataAppCollaborators,
  DataAppDeployment,
  DataAppDeploymentDetail,
  DataAppDeploymentsList,
  DataAppDeployResult,
  DataAppDetail,
  DataAppFilePutResult,
  DataAppFilesList,
  DataAppJobRun,
  DataAppJobRunDetail,
  DataAppJobRunsList,
  DataAppJobsList,
  DataAppLogs,
  DataAppPatchPayload,
  DataAppPatchResult,
  DataAppPushAddress,
  DataAppReadiness,
  DataAppSecretsList,
  DataAppSecretSetResult,
  DataAppSecretUnsetResult,
  DataAppStopResult,
  DataAppTable,
  DataAppQueryCost,
  DataAppUsage,
  AgentAccess,
  AgentAccessSync,
  AgentRef,
  QueryCostPeriod,
} from './types'
import { sessionFetch } from '../../api/sessionExpiry'
import type { ServiceAccount } from '../admin-users/types'

interface LooseGet {
  GET: (
    path: string,
    init: unknown,
  ) => Promise<{ data?: unknown; error?: unknown; response: Response }>
}

async function readBody(response: Response): Promise<unknown> {
  try {
    return await response.json()
  } catch {
    return null
  }
}

async function putRawFile(slug: string, path: string, file: File): Promise<DataAppFilePutResult> {
  const url = `/api/data-apps/${encodeURIComponent(slug)}/files/${encodeURIComponent(path)}`
  const response = await sessionFetch(url, {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': file.type || 'application/octet-stream' },
    body: file,
  })
  const body = await readBody(response)
  if (!response.ok)
    throw new ApiError(
      errorDetail(body, response),
      response.status,
      fieldErrors(body),
      rawDetail(body),
    )
  return body as DataAppFilePutResult
}

export function agentViewsSwitchedOff(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status === 404 &&
    (error.detail === 'agent_data_app_access_disabled' ||
      error.message === 'agent_data_app_access_disabled')
  )
}

export function agentAccessNeedsPostgres(error: unknown): boolean {
  return error instanceof ApiError && error.status === 501
}

export function filesUnavailableReason(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 503) return null
  const detail = error.detail as { error?: string; reason?: string } | undefined
  if (detail?.error !== 'data_app_files_unavailable') return null
  return detail.reason ?? 'unavailable'
}

export function asBroadShareConfirmation(error: unknown): BroadShareConfirmation | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  try {
    const detail = JSON.parse(error.message) as { error?: string; hint?: string; message?: string }
    if (
      detail.error === 'broad_share_needs_confirmation' ||
      detail.error === 'recipient_missing_package_grant' ||
      detail.error === 'service_app_share_needs_confirmation'
    ) {
      return {
        error: detail.error,
        hint: detail.message ?? detail.hint ?? 'Resend with confirmation to proceed anyway.',
      }
    }
  } catch {
    return null
  }
  return null
}

export function asCollaboratorConfirmation(error: unknown): string | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  try {
    const detail = JSON.parse(error.message) as { error?: string; message?: string }
    if (detail.error === 'collaborator_needs_confirmation') {
      return detail.message ?? 'Adding a collaborator needs your confirmation.'
    }
  } catch {
    return null
  }
  return null
}

const DEPLOYMENTS_LIST_LIMIT = 200

export function dataAppDetailApi(api: ApiClient) {
  return {
    collaborators: (slug: string): Promise<DataAppCollaborators> =>
      unwrap(api.GET('/api/data-apps/{slug}/collaborators', { params: { path: { slug } } })),
    setCollaborators: (
      slug: string,
      principals: { type: 'user' | 'group'; id: string }[],
      confirmOwnerDataAccess: boolean,
    ): Promise<DataAppCollaborators> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/collaborators', {
          params: { path: { slug } },
          body: { principals, confirm_owner_data_access: confirmOwnerDataAccess },
        }),
      ),
    get: (slug: string): Promise<DataAppDetail> =>
      unwrap(api.GET('/api/data-apps/{slug}', { params: { path: { slug } } })),
    serviceAccounts: (): Promise<ServiceAccount[]> =>
      unwrap(api.GET('/api/admin/service-accounts')),
    patch: (slug: string, payload: DataAppPatchPayload): Promise<DataAppPatchResult> =>
      unwrap(
        api.PATCH('/api/data-apps/{slug}', {
          params: { path: { slug } },
          body: payload,
        }),
      ),
    deploy: (slug: string, isDraft: boolean, sha?: string | null): Promise<DataAppDeployResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deploy', {
          params: { path: { slug } },
          body: isDraft ? { mode: 'dev' } : sha ? { sha } : {},
        }),
      ),
    start: (slug: string, sha: string): Promise<DataAppDeployResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deploy', {
          params: { path: { slug } },
          body: { sha },
        }),
      ),
    stop: (slug: string): Promise<DataAppStopResult> =>
      unwrap(api.POST('/api/data-apps/{slug}/stop', { params: { path: { slug } } })),
    pushAddress: (slug: string): Promise<DataAppPushAddress> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/git-credential', { params: { path: { slug } } }),
      ) as Promise<DataAppPushAddress>,
    logs: (slug: string, tail = 200): Promise<DataAppLogs> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/logs', {
          params: { path: { slug }, query: { tail } },
        }),
      ),
    usage: (slug: string, days: number): Promise<DataAppUsage> =>
      unwrap(
        (api as unknown as LooseGet).GET(`/api/data-apps/${encodeURIComponent(slug)}/usage`, {
          params: { query: { days } },
        }) as Promise<{ data?: DataAppUsage; error?: unknown; response: Response }>,
      ),
    queryCost: (slug: string, period: QueryCostPeriod): Promise<DataAppQueryCost> =>
      unwrap(
        (api as unknown as LooseGet).GET(`/api/data-apps/${encodeURIComponent(slug)}/query-cost`, {
          params: { query: { period } },
        }) as Promise<{ data?: DataAppQueryCost; error?: unknown; response: Response }>,
      ),
    setUsageTracking: (slug: string, enabled: boolean): Promise<DataAppPatchResult> =>
      unwrap(
        api.PATCH('/api/data-apps/{slug}', {
          params: { path: { slug } },
          body: { confirm_broad_share: false, usage_tracking: enabled } as DataAppPatchPayload,
        }),
      ),
    remove: (slug: string, deleteTables = false): Promise<void> =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}', {
          params: { path: { slug }, query: { delete_tables: deleteTables } },
        }),
      ),
    trash: (slug: string) =>
      unwrap(api.POST('/api/data-apps/{slug}/trash', { params: { path: { slug } } })),
    restore: (slug: string) =>
      unwrap(api.POST('/api/data-apps/{slug}/restore', { params: { path: { slug } } })),
    removeDraft: (parentSlug: string, draftSlug: string): Promise<void> =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/drafts/{draft_slug}', {
          params: { path: { slug: parentSlug, draft_slug: draftSlug } },
        }),
      ),
    readiness: (
      slug: string,
      opts: { serving?: boolean; signal?: AbortSignal } = {},
    ): Promise<DataAppReadiness> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/readiness', {
          params: { path: { slug }, query: opts.serving ? { serving: true } : undefined },
          signal: opts.signal,
        }) as unknown as Promise<{ data?: DataAppReadiness; error?: unknown; response: Response }>,
      ),
    secrets: (slug: string): Promise<DataAppSecretsList> =>
      unwrap(api.GET('/api/data-apps/{slug}/secrets', { params: { path: { slug } } })),
    setSecret: (slug: string, name: string, value: string): Promise<DataAppSecretSetResult> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/secrets/{name}', {
          params: { path: { slug, name } },
          body: { value },
        }),
      ),
    unsetSecret: (slug: string, name: string): Promise<DataAppSecretUnsetResult> =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/secrets/{name}', {
          params: { path: { slug, name } },
        }),
      ),
    deployments: (slug: string): Promise<DataAppDeploymentsList> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/deployments', {
          params: { path: { slug }, query: { limit: DEPLOYMENTS_LIST_LIMIT } },
        }),
      ),
    deploymentDetail: (slug: string, deploymentId: string): Promise<DataAppDeploymentDetail> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/deployments/{deployment_id}', {
          params: { path: { slug, deployment_id: deploymentId } },
        }),
      ),
    rollback: (slug: string, deploymentId: string, approve = false): Promise<DataAppDeployResult> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deployments/{deployment_id}/rollback', {
          params: { path: { slug, deployment_id: deploymentId } },
          body: { approve },
        }),
      ),
    approveDeployment: (slug: string, deploymentId: string): Promise<DataAppDeployment> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deployments/{deployment_id}/approve', {
          params: { path: { slug, deployment_id: deploymentId } },
        }),
      ),
    unapproveDeployment: (slug: string, deploymentId: string): Promise<DataAppDeployment> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/deployments/{deployment_id}/unapprove', {
          params: { path: { slug, deployment_id: deploymentId } },
        }),
      ),
    setDeploymentNote: (
      slug: string,
      deploymentId: string,
      note: string,
    ): Promise<DataAppDeployment> =>
      unwrap(
        api.PATCH('/api/data-apps/{slug}/deployments/{deployment_id}', {
          params: { path: { slug, deployment_id: deploymentId } },
          body: { note },
        }),
      ),
    tables: (slug: string): Promise<{ tables: DataAppTable[] }> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/tables', {
          params: { path: { slug } },
        }) as unknown as Promise<{
          data?: { tables: DataAppTable[] }
          error?: unknown
          response: Response
        }>,
      ),
    signals: (slug: string): Promise<AppSignals> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/signals', {
          params: { path: { slug } },
        } as never) as unknown as Promise<{
          data?: AppSignals
          error?: unknown
          response: Response
        }>,
      ),
    setSignalsFollow: (slug: string, kinds: string[] | null): Promise<AppSignals> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/signals/follow', {
          params: { path: { slug } },
          body: { kinds },
        } as never) as unknown as Promise<{
          data?: AppSignals
          error?: unknown
          response: Response
        }>,
      ),
    refreshSignals: (slug: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/signals/snapshots', {
          params: { path: { slug } },
        } as never) as unknown as Promise<{ data?: unknown; error?: unknown; response: Response }>,
      ),
    agentAccess: (slug: string): Promise<AgentAccess> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/agent-access', {
          params: { path: { slug } },
        } as never) as unknown as Promise<{
          data?: AgentAccess
          error?: unknown
          response: Response
        }>,
      ),
    setAgentAccess: (slug: string, enabled: boolean): Promise<AgentAccess> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/agent-access', {
          params: { path: { slug } },
          body: { enabled },
        } as never) as unknown as Promise<{
          data?: AgentAccess
          error?: unknown
          response: Response
        }>,
      ),
    setAllowedAgents: (slug: string, allowedAgents: string[] | null): Promise<AgentAccess> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/agent-access', {
          params: { path: { slug } },
          body: { allowed_agents: allowedAgents },
        } as never) as unknown as Promise<{
          data?: AgentAccess
          error?: unknown
          response: Response
        }>,
      ),
    changeAppendAgents: (
      slug: string,
      change: { add: string[]; remove: string[] },
    ): Promise<AgentAccess> =>
      unwrap(
        api.PUT('/api/data-apps/{slug}/agent-access', {
          params: { path: { slug } },
          body: { append_agents_add: change.add, append_agents_remove: change.remove },
        } as never) as unknown as Promise<{
          data?: AgentAccess
          error?: unknown
          response: Response
        }>,
      ),
    agentOptions: async (): Promise<AgentRef[]> => {
      const out = (await unwrap(
        api.GET('/api/v1/agents', {
          params: { query: { view: 'picker' } },
        } as never) as unknown as Promise<{
          data?: { data?: AgentRef[] }
          error?: unknown
          response: Response
        }>,
      )) as { data?: AgentRef[] } | undefined
      return out?.data ?? []
    },
    syncAgentAccess: (slug: string): Promise<AgentAccessSync> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/agent-access/sync', {
          params: { path: { slug } },
        } as never) as unknown as Promise<{
          data?: AgentAccessSync
          error?: unknown
          response: Response
        }>,
      ),
    files: (slug: string): Promise<DataAppFilesList> =>
      unwrap(api.GET('/api/data-apps/{slug}/files', { params: { path: { slug } } })),
    jobs: (slug: string): Promise<DataAppJobsList> =>
      unwrap(api.GET('/api/data-apps/{slug}/jobs', { params: { path: { slug } } })),
    runJob: (
      slug: string,
      name: string,
      params?: Record<string, unknown>,
    ): Promise<DataAppJobRun> =>
      unwrap(
        api.POST('/api/data-apps/{slug}/jobs/{name}/runs', {
          params: { path: { slug, name } },
          body: params && Object.keys(params).length > 0 ? { params } : {},
        }),
      ),
    jobRuns: (slug: string, name: string): Promise<DataAppJobRunsList> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/jobs/{name}/runs', {
          params: { path: { slug, name }, query: { limit: 50 } },
        }),
      ),
    jobRun: (slug: string, name: string, runId: string): Promise<DataAppJobRunDetail> =>
      unwrap(
        api.GET('/api/data-apps/{slug}/jobs/{name}/runs/{run_id}', {
          params: { path: { slug, name, run_id: runId } },
        }),
      ),
    putFile: (slug: string, path: string, file: File): Promise<DataAppFilePutResult> =>
      putRawFile(slug, path, file),
    deleteFile: (slug: string, path: string): Promise<void> =>
      unwrap(
        api.DELETE('/api/data-apps/{slug}/files/{path}', {
          params: { path: { slug, path } },
        }),
      ),
  }
}

export type { DataAppDeployment }
