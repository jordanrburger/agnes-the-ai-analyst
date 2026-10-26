import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  Collection,
  CreateDigestRequest,
  DigestDetail,
  DigestPreview,
  UpdateDigestRequest,
} from './types'

export function digestsApi(api: ApiClient) {
  return {
    list: async (): Promise<DigestPreview[]> => {
      const body = await unwrap(api.GET('/api/admin/knowledge-digests'))
      return body.items
    },
    create: (body: CreateDigestRequest) =>
      unwrap(api.POST('/api/admin/knowledge-digests', { body })),
    update: (digest_id: string, body: UpdateDigestRequest) =>
      unwrap(
        api.PUT('/api/admin/knowledge-digests/{digest_id}', {
          params: { path: { digest_id } },
          body,
        }),
      ),
    get: (digest_id: string): Promise<DigestDetail> =>
      unwrap(
        api.GET('/api/admin/knowledge-digests/{digest_id}', { params: { path: { digest_id } } }),
      ),
    remove: (digest_id: string) =>
      unwrap(
        api.DELETE('/api/admin/knowledge-digests/{digest_id}', { params: { path: { digest_id } } }),
      ),
    collections: async (): Promise<Collection[]> => {
      // /api/collections has no response model yet; the legacy page reads .items the same way.
      const body = (await unwrap(api.GET('/api/collections'))) as
        | { items?: Collection[] }
        | undefined
      return body?.items ?? []
    },
  }
}
