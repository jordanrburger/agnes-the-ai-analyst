import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { DbJobStatus, DbState, MigrateRequest } from './types'

export function dbStateApi(api: ApiClient) {
  return {
    getState: (): Promise<DbState> => unwrap(api.GET('/api/admin/db/state')),
    migrate: (body: MigrateRequest) => unwrap(api.POST('/api/admin/db/migrate', { body })),
    getJob: (job_id: string): Promise<DbJobStatus> =>
      unwrap(api.GET('/api/admin/db/job/{job_id}', { params: { path: { job_id } } })),
    cancelJob: (job_id: string) =>
      unwrap(api.POST('/api/admin/db/cancel/{job_id}', { params: { path: { job_id } } })),
  }
}
