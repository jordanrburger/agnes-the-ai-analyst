import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { CancelSyncResponse, JobRecord, SyncStatusResponse, TableRegistryRow } from './types'

export interface TriggerResult {
  jobId: string | null
  alreadyRunning: boolean
}

function jobIdFromConflict(message: string): string | null {
  try {
    const parsed: unknown = JSON.parse(message)
    if (parsed && typeof parsed === 'object' && 'job_id' in parsed) {
      const jobId = (parsed as { job_id: unknown }).job_id
      return typeof jobId === 'string' ? jobId : null
    }
  } catch {
    return null
  }
  return null
}

export class RegistryBusyError extends Error {}

export function syncApi(api: ApiClient) {
  return {
    registry: async (): Promise<TableRegistryRow[]> => {
      const { data, error, response } = await api.GET('/api/admin/registry', {
        headers: { 'X-Agnes-Registry-Poll': '1' },
      })
      if (response.status === 503) throw new RegistryBusyError('Registry read already in progress')
      if (error !== undefined || !response.ok) {
        throw new ApiError(response.statusText || `HTTP ${response.status}`, response.status)
      }
      return data?.tables ?? []
    },
    status: (): Promise<SyncStatusResponse> => unwrap(api.GET('/api/sync/status')),
    job: async (jobId: string): Promise<JobRecord> => {
      const envelope = await unwrap(
        api.GET('/api/jobs/{job_id}', { params: { path: { job_id: jobId } } }),
      )
      return envelope.job
    },
    liveJob: async (): Promise<JobRecord | null> => {
      for (const status of ['running', 'queued']) {
        const body = (await unwrap(
          api.GET('/api/jobs', { params: { query: { kind: 'data-refresh', status, limit: 1 } } }),
        )) as { jobs?: JobRecord[] }
        const job = body.jobs?.[0]
        if (job) return job
      }
      return null
    },
    cancel: (jobId: string): Promise<CancelSyncResponse> =>
      unwrap(api.POST('/api/sync/cancel', { body: { job_id: jobId } })),
    trigger: async (tables?: string[]): Promise<TriggerResult> => {
      try {
        const body = await unwrap(api.POST('/api/sync/trigger', tables ? { body: { tables } } : {}))
        return { jobId: body.job_id, alreadyRunning: false }
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) {
          return { jobId: jobIdFromConflict(e.message), alreadyRunning: true }
        }
        throw e
      }
    },
  }
}
