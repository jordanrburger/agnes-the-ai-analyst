import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'

export type GrantFailure = 'denied' | 'unavailable' | 'failed'

export function grantFailure(error: unknown): GrantFailure {
  if (!(error instanceof ApiError)) return 'failed'
  if (error.status === 403 && error.message.includes('preview_owner_only')) return 'unavailable'
  if (error.status === 401 || error.status === 403 || error.status === 404) return 'denied'
  if (error.status === 400 || error.status === 501) return 'unavailable'
  return 'failed'
}

export const dataAppViewApi = (api: ApiClient) => ({
  previewGrant: async (slug: string): Promise<void> => {
    const { error, response } = await api.POST('/api/data-apps/{slug}/preview-grant', {
      params: { path: { slug } },
      body: { purpose: 'view' },
    })
    if (error !== undefined || !response.ok) {
      throw new ApiError(
        `${response.status} ${response.statusText}`.trim(),
        response.status,
        [],
        error,
      )
    }
  },
})
