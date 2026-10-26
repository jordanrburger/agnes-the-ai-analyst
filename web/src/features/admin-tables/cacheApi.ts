import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export type WarmupStatus = 'pending' | 'warming' | 'fresh' | 'error'

export interface WarmupRow {
  table_id: string
  status: WarmupStatus
  duration_ms?: number | null
  error?: string | null
}

export type WarmupState =
  | { state: 'never_run' }
  | {
      state?: undefined
      run_id: string
      trigger?: string
      started_at?: string
      completed_at?: string | null
      total: number
      completed: number
      failed: number
      rows?: Record<string, WarmupRow>
    }

export function cacheApi(api: ApiClient) {
  return {
    status: async (): Promise<WarmupState> =>
      (await unwrap(api.GET('/api/admin/cache-warmup/status'))) as WarmupState,
    run: async (): Promise<{ run_id?: string; status?: string }> =>
      (await unwrap(api.POST('/api/admin/cache-warmup/run'))) as {
        run_id?: string
        status?: string
      },
  }
}

export type CacheClient = ReturnType<typeof cacheApi>

export function warmupInProgress(state: WarmupState | undefined): boolean {
  return !!state && state.state === undefined && (state.completed_at ?? null) === null
}
