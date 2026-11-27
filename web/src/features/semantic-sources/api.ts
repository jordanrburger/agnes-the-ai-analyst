import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  CreateSemanticSourceRequest,
  SemanticSource,
  SemanticPreviewRequest,
  SemanticSourcePreview,
  SemanticSourceSyncReport,
  UpdateSemanticSourceRequest,
} from './types'

export function semanticSourcesApi(api: ApiClient) {
  return {
    list: (): Promise<SemanticSource[]> => unwrap(api.GET('/api/admin/semantic-sources')),
    create: (body: CreateSemanticSourceRequest): Promise<SemanticSource> =>
      unwrap(api.POST('/api/admin/semantic-sources', { body })),
    update: (source_id: string, body: UpdateSemanticSourceRequest): Promise<SemanticSource> =>
      unwrap(
        api.PUT('/api/admin/semantic-sources/{source_id}', {
          params: { path: { source_id } },
          body,
        }),
      ),
    remove: (source_id: string) =>
      unwrap(
        api.DELETE('/api/admin/semantic-sources/{source_id}', {
          params: { path: { source_id } },
        }),
      ),
    setSecret: (source_id: string, value: string) =>
      unwrap(
        api.PUT('/api/admin/semantic-sources/{source_id}/secret', {
          params: { path: { source_id } },
          body: { value },
        }),
      ),
    clearSecret: (source_id: string) =>
      unwrap(
        api.DELETE('/api/admin/semantic-sources/{source_id}/secret', {
          params: { path: { source_id } },
        }),
      ),
    preview: (body: SemanticPreviewRequest): Promise<SemanticSourcePreview> =>
      unwrap(api.POST('/api/admin/semantic-sources/preview', { body })),
    sync: (source_id: string): Promise<SemanticSourceSyncReport> =>
      unwrap(
        api.POST('/api/admin/semantic-sources/{source_id}/sync', {
          params: { path: { source_id } },
        }),
      ),
  }
}
