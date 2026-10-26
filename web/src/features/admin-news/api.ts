import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import type { ServerSanitizedHtml } from '../../patterns/ProseView'

export type NewsVersion = components['schemas']['NewsVersion']
export type NewsVersionSummary = components['schemas']['NewsVersionSummary']

export interface NewsDraftInput {
  intro: string
  content: string
}

export interface NewsPreview {
  intro: ServerSanitizedHtml
  content: ServerSanitizedHtml
}

export function adminNewsApi(api: ApiClient) {
  return {
    current: async (): Promise<NewsVersion | null> => {
      const current = await unwrap(api.GET('/api/admin/news/current'))
      return 'version' in current ? current : null
    },
    draft: async (): Promise<NewsVersion | null> => {
      try {
        return await unwrap(api.GET('/api/admin/news/draft'))
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null
        throw error
      }
    },
    versions: async (): Promise<NewsVersionSummary[]> =>
      (await unwrap(api.GET('/api/admin/news/versions'))).versions,
    saveDraft: (body: NewsDraftInput, expectedVersion: number): Promise<NewsVersion> =>
      unwrap(
        api.PUT('/api/admin/news/draft', {
          params: { query: { expected_version: expectedVersion } },
          body,
        }),
      ),
    publish: (expectedVersion: number): Promise<NewsVersion> =>
      unwrap(
        api.POST('/api/admin/news/publish', {
          params: { query: { expected_version: expectedVersion } },
        }),
      ),
    unpublish: (version: number): Promise<NewsVersion> =>
      unwrap(api.POST('/api/admin/news/unpublish/{version}', { params: { path: { version } } })),
    preview: (body: NewsDraftInput): Promise<NewsPreview> =>
      unwrap(api.POST('/api/admin/news/preview', { body })) as Promise<NewsPreview>,
  }
}

export type AdminNewsApi = ReturnType<typeof adminNewsApi>
