import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { libraryApi } from '../library/api'
import { searchDocuments, type SearchNarrowing } from '../library/DocumentHits'
import type {
  CollectionFacts,
  CollectionFile,
  CollectionPage,
  CollectionSearch,
  FolderReindexQueued,
  FolderReindexStatus,
} from './types'

const FOLDER_SCAN_PAGES = 40

export const collectionApi = (api: ApiClient) => ({
  page: (slug: string, search: CollectionSearch): Promise<CollectionPage> =>
    unwrap(
      api.GET('/api/library/collections/{slug}', {
        params: {
          path: { slug },
          query: {
            q: search.q,
            status: search.status,
            folder: search.folder,
            files_page: search.files_page,
          },
        },
      }),
    ),
  filesIn: async (slug: string, folder: string): Promise<CollectionFile[]> => {
    const found: CollectionFile[] = []
    for (let page = 1; page <= FOLDER_SCAN_PAGES; page += 1) {
      const result = await unwrap(
        api.GET('/api/library/collections/{slug}', {
          params: { path: { slug }, query: { folder: folder || undefined, files_page: page } },
        }),
      )
      found.push(...result.files)
      if (page >= result.files_total_pages) break
    }
    return found
  },
  facts: (slug: string, factsPage: number | undefined): Promise<CollectionFacts> =>
    unwrap(
      api.GET('/api/library/collections/{slug}/facts', {
        params: { path: { slug }, query: { facts_page: factsPage } },
      }),
    ),
  update: async (id: string, body: { name?: string; description?: string }): Promise<void> => {
    await unwrap(
      api.PATCH('/api/collections/{collection_id}', {
        params: { path: { collection_id: id } },
        body,
      }),
    )
  },
  remove: async (id: string): Promise<void> => {
    await unwrap(
      api.DELETE('/api/collections/{collection_id}', { params: { path: { collection_id: id } } }),
    )
  },
  removeFile: async (id: string, fileId: string): Promise<void> => {
    await unwrap(
      api.DELETE('/api/collections/{collection_id}/files/{file_id}', {
        params: { path: { collection_id: id, file_id: fileId } },
      }),
    )
  },
  reingest: async (id: string, fileId: string): Promise<void> => {
    await unwrap(
      api.POST('/api/collections/{collection_id}/files/{file_id}/reingest', {
        params: { path: { collection_id: id, file_id: fileId } },
      }),
    )
  },
  upload: (id: string, files: File[], folder?: string) =>
    libraryApi(api).uploadFiles(id, files, folder, folder !== undefined),
  searchDocuments: (corpusId: string, q: string, signal?: AbortSignal, narrow?: SearchNarrowing) =>
    searchDocuments(api, q, corpusId, signal, narrow),
  startReindex: (
    id: string,
    target: { link: string } | { path: string },
    confirmLarge: boolean,
  ): Promise<FolderReindexQueued> =>
    unwrap(
      api.POST('/api/collections/{collection_id}/folder-reindex', {
        params: { path: { collection_id: id } },
        body: { ...target, confirm_large: confirmLarge },
      }),
    ),
  reindexStatus: (id: string, jobId: string): Promise<FolderReindexStatus> =>
    unwrap(
      api.GET('/api/collections/{collection_id}/folder-reindex/{job_id}', {
        params: { path: { collection_id: id, job_id: jobId } },
      }),
    ),
})

export type CollectionClient = ReturnType<typeof collectionApi>
