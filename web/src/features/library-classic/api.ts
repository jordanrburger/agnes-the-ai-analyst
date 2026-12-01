import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { FolderFiles, LibraryDestinationKey, LibraryPage } from './types'

export const KEYS = {
  all: ['library'] as const,
  page: (destination?: LibraryDestinationKey) => ['library', 'page', destination ?? ''] as const,
  folder: (id: string, q: string) => ['library', 'folder', id, q] as const,
  folderRows: (id: string, q: string) => ['library', 'folder-rows', id, q] as const,
}

const formBody = (fields: Record<string, string | File[]>) => {
  const form = new FormData()
  for (const [key, value] of Object.entries(fields)) {
    if (typeof value === 'string') form.append(key, value)
    else for (const file of value) form.append(key, file)
  }
  return form
}

export interface CreatedCollection {
  id: string
  slug?: string | null
  name?: string
}

export interface FolderPeek extends FolderFiles {
  peeked: boolean
}

export function libraryApi(api: ApiClient) {
  const folderFiles = (id: string, q: string): Promise<FolderFiles> =>
    unwrap(
      api.GET('/api/library/folders/{collection_id}/files', {
        params: { path: { collection_id: id }, query: q ? { q } : {} },
      }),
    )
  return {
    page: (destination?: LibraryDestinationKey): Promise<LibraryPage> =>
      unwrap(
        api.GET('/api/library/page', {
          params: { query: destination ? { destination } : {} },
        }),
      ),
    folderFiles,
    folderPeek: async (id: string, q: string): Promise<FolderPeek> => {
      const matches = await folderFiles(id, q)
      if (!q || matches.files.length > 0) return { ...matches, peeked: !q }
      return { ...(await folderFiles(id, '')), peeked: true }
    },
    setMembership: async (kind: string, id: string, add: boolean): Promise<void> => {
      const params = { params: { path: { kind, item_id: id } } }
      await unwrap(
        add
          ? api.POST('/api/library/{kind}/{item_id}/membership', params)
          : api.DELETE('/api/library/{kind}/{item_id}/membership', params),
      )
    },
    makePrivate: async (id: string): Promise<void> => {
      await unwrap(
        api.PUT('/api/store/entities/{entity_id}', {
          params: { path: { entity_id: id } },
          body: { access: 'private' },
          bodySerializer: (body) => formBody(body as Record<string, string>),
        }),
      )
    },
    createCollection: async (name: string, isFolder = false): Promise<CreatedCollection> =>
      (await unwrap(
        api.POST('/api/collections', { body: { name, is_folder: isFolder } }),
      )) as CreatedCollection,
    uploadFiles: async (
      collectionId: string,
      files: File[],
      targetIsFolder = false,
    ): Promise<{ rejected: boolean }> => {
      const { error, response } = await api.POST('/api/collections/{collection_id}/files', {
        params: {
          path: { collection_id: collectionId },
          query: { target_is_folder: targetIsFolder || undefined },
        },
        body: { files: files as unknown as string[] },
        bodySerializer: () => formBody({ files }),
      })
      if (error !== undefined && response.status !== 422) throw new Error(`HTTP ${response.status}`)
      return { rejected: response.status === 422 }
    },
    moveFile: async (sourceId: string, fileId: string, targetId: string): Promise<void> => {
      await unwrap(
        api.POST('/api/collections/{collection_id}/files/{file_id}/move', {
          params: { path: { collection_id: sourceId, file_id: fileId } },
          body: { target_collection_id: targetId, target_is_folder: true },
        }),
      )
    },
  }
}

export type LibraryClient = ReturnType<typeof libraryApi>
