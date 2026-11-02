import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { listAllDesignSystems } from '../artifacts-filters/api'
import type { DesignSystemChoice, FileGraph, FilePage, PublishBody } from './types'

const designChoices = (raw: unknown): DesignSystemChoice[] => {
  const rows =
    raw !== null && typeof raw === 'object' && 'data' in raw && Array.isArray(raw.data)
      ? raw.data
      : []
  return rows.flatMap((row: unknown) => {
    if (row === null || typeof row !== 'object') return []
    const entry = Object.fromEntries(Object.entries(row))
    const version = entry.head_version
    if (typeof entry.id !== 'string' || typeof version !== 'number' || !version) return []
    return [
      {
        value: `${entry.id}@${version}`,
        label: `${String(entry.name ?? '')} (${String(entry.slug ?? '')}) · v${version}`,
      },
    ]
  })
}

export const fileApi = (api: ApiClient) => ({
  page: (slug: string, fileId: string): Promise<FilePage> =>
    unwrap(
      api.GET('/api/library/collections/{slug}/files/{file_id}', {
        params: { path: { slug, file_id: fileId } },
      }),
    ),
  graph: (slug: string, fileId: string): Promise<FileGraph> =>
    unwrap(
      api.GET('/api/library/collections/{slug}/files/{file_id}/graph', {
        params: { path: { slug, file_id: fileId } },
      }),
    ),
  remove: async (collectionId: string, fileId: string): Promise<void> => {
    await unwrap(
      api.DELETE('/api/collections/{collection_id}/files/{file_id}', {
        params: { path: { collection_id: collectionId, file_id: fileId } },
      }),
    )
  },
  publish: (collectionId: string, fileId: string, body: PublishBody) =>
    unwrap(
      api.POST('/api/collections/{collection_id}/files/{file_id}/publish', {
        params: { path: { collection_id: collectionId, file_id: fileId } },
        body,
      }),
    ),
  designSystems: async (): Promise<DesignSystemChoice[]> =>
    designChoices(await listAllDesignSystems(api)),
})

export type FileClient = ReturnType<typeof fileApi>
