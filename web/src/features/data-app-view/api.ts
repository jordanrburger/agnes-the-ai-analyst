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

function failure(response: Response, error: unknown): ApiError {
  return new ApiError(
    `${response.status} ${response.statusText}`.trim(),
    response.status,
    [],
    error,
  )
}

export const uiCommandsApi = (api: ApiClient) => ({
  poll: async (slug: string, wait: number, signal: AbortSignal): Promise<unknown> => {
    const { data, error, response } = await api.GET('/api/data-apps/{slug}/ui-commands', {
      params: { path: { slug }, query: { wait } },
      signal,
    })
    if (error !== undefined || !response.ok) throw failure(response, error)
    return data
  },
  report: async (
    slug: string,
    id: string,
    body: { ok: boolean; message: string; result?: unknown; declined?: boolean },
  ): Promise<void> => {
    const { error, response } = await api.POST(
      '/api/data-apps/{slug}/ui-commands/{command_id}/result',
      {
        params: { path: { slug, command_id: id } },
        body: { ...body, declined: body.declined ?? false },
      },
    )
    if (error !== undefined || !response.ok) throw failure(response, error)
  },
})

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
