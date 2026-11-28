import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { FolderFiles, LibraryDestinationKey, LibraryPage, PluginDetail } from './types'

export const KEYS = {
  all: ['library'] as const,
  page: (destination?: LibraryDestinationKey) => ['library', 'page', destination ?? ''] as const,
  folder: (id: string, q: string) => ['library', 'folder', id, q] as const,
  folderRows: (id: string, q: string) => ['library', 'folder-rows', id, q] as const,
  plugin: (detailPath: string) => ['library', 'plugin', detailPath] as const,
}

const CURATED = /^\/marketplace\/curated\/([^/?#]+)\/([^/?#]+)/
const FLEA = /^\/marketplace\/flea\/([^/?#]+)/

const formBody = (fields: Record<string, string | (File | string)[]>) => {
  const form = new FormData()
  for (const [key, value] of Object.entries(fields)) {
    if (typeof value === 'string') form.append(key, value)
    else for (const item of value) form.append(key, item)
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
    pluginDetail: async (detailPath: string): Promise<PluginDetail | null> => {
      const curated = CURATED.exec(detailPath)
      if (curated)
        return unwrap(
          api.GET('/api/marketplace/curated/{marketplace_id}/{plugin_name}', {
            params: {
              path: {
                marketplace_id: decodeURIComponent(curated[1]!),
                plugin_name: decodeURIComponent(curated[2]!),
              },
            },
          }),
        )
      const flea = FLEA.exec(detailPath)
      if (flea)
        return unwrap(
          api.GET('/api/marketplace/flea/{entity_id}/detail', {
            params: { path: { entity_id: decodeURIComponent(flea[1]!) } },
          }),
        )
      return null
    },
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
      folder?: string,
      targetIsFolder = false,
    ): Promise<{ rejected: boolean }> => {
      const paths =
        folder === undefined
          ? []
          : files.map((file) => (folder ? `${folder}/${file.name}` : file.name))
      const result = await api.POST('/api/collections/{collection_id}/files', {
        params: {
          path: { collection_id: collectionId },
          query: { target_is_folder: targetIsFolder || undefined },
        },
        body: { files: files as unknown as string[] },
        bodySerializer: () => formBody(paths.length ? { files, paths } : { files }),
      })
      const rejected = result.response.status === 422
      if (!rejected) await unwrap(Promise.resolve(result))
      return { rejected }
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
