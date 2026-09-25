import type { ApiClient } from '../../api/client'
import type {
  Collection,
  CreateDigestRequest,
  DigestDetail,
  DigestPreview,
  UpdateDigestRequest,
} from './types'

// Mirrors the legacy page's `detail` extraction: FastAPI's {detail} first, then
// the HTTP status, so toasts read "Save failed: <detail>" exactly as before.
export function errorDetail(error: unknown, response?: Response): string {
  if (error && typeof error === 'object' && 'detail' in error) {
    const d = (error as { detail: unknown }).detail
    if (typeof d === 'string') return d
    return JSON.stringify(d)
  }
  if (response) return `HTTP ${response.status}`
  return error instanceof Error ? error.message : String(error)
}

async function unwrap<T>(
  p: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await p
  if (error !== undefined || !response.ok) throw new Error(errorDetail(error, response))
  return data as T
}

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
        { items?: Collection[] } | undefined
      return body?.items ?? []
    },
  }
}
