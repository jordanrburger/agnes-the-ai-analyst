import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  CoverageSource,
  FeedbackItem,
  HealthReport,
  Mute,
  PageContext,
  UnreadableTable,
} from './types'

export function needsPostgres(error: unknown): boolean {
  return error instanceof ApiError && error.status === 501
}

export function isSwitchedOff(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function semanticLayerApi(api: ApiClient) {
  return {
    context: async (): Promise<PageContext> =>
      unwrap(api.GET('/api/admin/semantic-layer/page-context')),
    coverage: async (): Promise<CoverageSource[]> =>
      (await unwrap(api.GET('/api/admin/semantic-model/coverage'))).sources,
    health: async (): Promise<HealthReport> => unwrap(api.GET('/api/admin/semantic-layer/health')),
    mutes: async (): Promise<Mute[]> =>
      (await unwrap(api.GET('/api/admin/semantic-layer/mutes'))).items,
    mute: async (scope: string, reason: string, expiresAt: string | null): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/semantic-layer/mutes', {
          body: { scope, reason: reason || null, expires_at: expiresAt },
        }),
      )
    },
    unmute: async (muteId: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/semantic-layer/mutes/{mute_id}', {
          params: { path: { mute_id: muteId } },
        }),
      )
    },
    tag: async (sourceId: string, resourceType: string, resourceId: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/semantic-model/coverage/tags', {
          body: { source_id: sourceId, resource_type: resourceType, resource_id: resourceId },
        }),
      )
    },
    feedback: async (status: string): Promise<FeedbackItem[]> =>
      (
        await unwrap(
          api.GET('/api/admin/semantic-feedback', {
            params: { query: status ? { status } : {} },
          }),
        )
      ).items,
    resolve: async (feedbackId: string, note: string): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/semantic-feedback/{feedback_id}/resolve', {
          params: { path: { feedback_id: feedbackId } },
          body: { resolution_note: note },
        }),
      )
    },
    drafterUnreadable: async (): Promise<UnreadableTable[]> =>
      (await unwrap(api.GET('/api/admin/semantic-coverage/drafter-access'))).tables,
    grantDrafter: async (tableIds: string[]): Promise<void> => {
      await unwrap(
        api.POST('/api/admin/semantic-coverage/drafter-access', { body: { table_ids: tableIds } }),
      )
    },
    refresh: async (): Promise<void> => {
      await unwrap(api.POST('/api/admin/run-semantic-sources-refresh'))
    },
  }
}
