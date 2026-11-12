import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { libraryApi } from '../library/api'
import type {
  CollectionFacts,
  CollectionFile,
  CollectionPage,
  CollectionSearch,
  ContentHit,
  ContentResults,
  FolderReindexQueued,
  FolderReindexStatus,
} from './types'

const asRecord = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' ? Object.fromEntries(Object.entries(value)) : {}

const asText = (value: unknown): string | undefined =>
  typeof value === 'string' && value !== '' ? value : undefined

const toHit = (raw: unknown): ContentHit => {
  const hit = asRecord(raw)
  return {
    fileId: asText(hit.file_id),
    filename: asText(hit.filename) ?? 'Untitled file',
    text: asText(hit.text) ?? '',
    nameMatch: hit.matched_on === 'filename',
  }
}

export const toContentResults = (raw: unknown): ContentResults => {
  const data = asRecord(raw)
  const results = Array.isArray(data.results) ? data.results : []
  return {
    hits: results.map(toHit),
    hint: asText(data.hint),
    lexicalOnly: data.retrieval === 'lexical_only',
  }
}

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
    libraryApi(api).uploadFiles(id, files, folder),
  searchContents: async (corpusId: string, q: string): Promise<ContentResults> =>
    toContentResults(
      await unwrap(
        api.GET('/api/collections/search', {
          params: { query: { q, corpus_id: corpusId, k: 10 } },
        }),
      ),
    ),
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
