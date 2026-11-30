import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { artifactsFiltersApi } from '../artifacts-filters/api'

export type ActionPreview = components['schemas']['ActionPreview']
export type ActionPreviewRef = components['schemas']['ActionPreviewRef']
export type ShareState = components['schemas']['ShareStateResponse']
export type SetShares = components['schemas']['SetSharesRequest']
export type NearbyResponse = components['schemas']['ArtifactNearbyResponse']

export type NearbyAnswer = { off: true } | { off: false; answer: NearbyResponse }

export type EmbedCode =
  | { ok: true; code: string | null }
  | { ok: false; status: number; code: string }

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

export const bodyCode = (body: unknown): string => {
  if (!isRecord(body)) return ''
  const detail = body.detail
  if (isRecord(detail)) {
    const named = detail.error ?? detail.kind
    if (typeof named === 'string') return named
  }
  return typeof body.error === 'string' ? body.error : ''
}

export const bodyMessage = (body: unknown): { message: string; hint: string } => {
  const detail = isRecord(body) ? body.detail : undefined
  if (!isRecord(detail)) return { message: '', hint: '' }
  return {
    message: typeof detail.message === 'string' ? detail.message : '',
    hint: typeof detail.hint === 'string' ? detail.hint : '',
  }
}

export class ArtifactCallError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly message: string,
    readonly hint: string,
  ) {
    super(message || code || `HTTP ${status}`)
  }
}

const failure = (response: Response, body: unknown): ArtifactCallError => {
  const { message, hint } = bodyMessage(body)
  return new ArtifactCallError(response.status, bodyCode(body), message, hint)
}

export const artifactsApi = (api: ApiClient) => {
  const shared = artifactsFiltersApi(api)
  return {
    embedCode: async (
      ref: string,
      version: number,
      purpose: 'embed' | 'ask',
    ): Promise<EmbedCode> => {
      const { data, error, response } = await api.POST('/api/artifacts/{artifact_id}/embed-codes', {
        params: { path: { artifact_id: ref } },
        body: { versions: [version], purpose },
      })
      if (!response.ok || data === undefined)
        return { ok: false, status: response.status, code: bodyCode(error) }
      const code = data.codes[String(version)]
      return { ok: true, code: typeof code === 'string' && code ? code : null }
    },
    trash: (id: string): Promise<void> => shared.trash(id),
    shares: async (id: string): Promise<ShareState> => {
      const { data, error, response } = await api.GET(
        '/api/sharing/{resource_type}/{resource_id}',
        {
          params: { path: { resource_type: 'artifact', resource_id: id } },
        },
      )
      if (!response.ok || data === undefined) throw failure(response, error)
      return data
    },
    setShares: async (id: string, body: SetShares): Promise<void> => {
      const { error, response } = await api.PUT('/api/sharing/{resource_type}/{resource_id}', {
        params: { path: { resource_type: 'artifact', resource_id: id } },
        body,
      })
      if (!response.ok) throw failure(response, error)
    },
    restore: async (id: string): Promise<void> => {
      await shared.restore(id)
    },
    artifactIdOf: async (shareId: string): Promise<string | null> => {
      const { data } = await api.GET('/api/artifacts/by-share/{share_id}', {
        params: { path: { share_id: shareId } },
      })
      return data?.id ?? null
    },
    nearby: async (artifactId: string, limit: number): Promise<NearbyAnswer> => {
      const { data, error, response } = await api.GET('/api/artifacts/{artifact_id}/nearby', {
        params: { path: { artifact_id: artifactId }, query: { limit } },
      })
      if (response.status === 404 && bodyCode(error) === 'better_search_disabled')
        return { off: true }
      if (!response.ok || data === undefined) throw failure(response, error)
      return { off: false, answer: data }
    },
    readerUrl: async (artifactId: string): Promise<string | null> => {
      const { data } = await api.GET('/api/artifacts/{artifact_id}', {
        params: { path: { artifact_id: artifactId } },
      })
      return data?.url ?? null
    },
    comment: async (artifactId: string, threadId: string) => {
      const { data } = await api.GET('/api/artifacts/{artifact_id}/comments/{thread_id}', {
        params: { path: { artifact_id: artifactId, thread_id: threadId } },
      })
      return data ?? null
    },
    actionPreview: async (ref: ActionPreviewRef): Promise<ActionPreview> => {
      const { data, error, response } = await api.GET(
        '/api/artifacts/{artifact_id}/actions/{action_id}/previews/{preview_id}',
        {
          params: {
            path: { artifact_id: ref.artifact, action_id: ref.action, preview_id: ref.preview },
          },
        },
      )
      if (!response.ok || data === undefined) throw failure(response, error)
      return data
    },
  }
}

export type ArtifactsApi = ReturnType<typeof artifactsApi>
