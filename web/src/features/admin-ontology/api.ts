import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Draft = components['schemas']['OntologyDraftOut']
export type DraftUpdate = components['schemas']['OntologyDraftUpdate']
export type DryRun = components['schemas']['OntologyDryRunOut']
export type Collection = components['schemas']['CollectionOut']
export type TypeMap = components['schemas']['GraphTypeMapOut']
export type TypeDefs = Record<string, Record<string, unknown>>

export interface SampleEntry {
  collection_id: string
  file_id: string
  name: string
}

export interface CollectionFiles {
  files: { id: string; name: string }[]
  total: number
}

export interface OntologyData {
  draft: Draft
  collections: Collection[] | null
  typeMap: TypeMap | null
}

export const DRAFT_ID_KEY = 'agnes_ontology_draft_id'
export const FILE_LIST_LIMIT = 200

function storedDraftId(): string | null {
  try {
    return window.localStorage.getItem(DRAFT_ID_KEY)
  } catch {
    return null
  }
}

function storeDraftId(id: string) {
  try {
    window.localStorage.setItem(DRAFT_ID_KEY, id)
  } catch {
    return
  }
}

export function nodeTypes(draft: Draft): TypeDefs {
  return (draft.node_types ?? {}) as TypeDefs
}

export function edgeTypes(draft: Draft): TypeDefs {
  return (draft.edge_types ?? {}) as TypeDefs
}

export function documentSample(draft: Draft): SampleEntry[] {
  return (draft.document_sample ?? []).flatMap((entry) => {
    if (!entry || typeof entry !== 'object') return []
    const { collection_id, file_id, name } = entry as Partial<SampleEntry>
    if (!collection_id || !file_id) return []
    return [{ collection_id, file_id, name: name ?? file_id }]
  })
}

export function ontologyApi(api: ApiClient) {
  const draftPath = (draftId: string) => ({ params: { path: { draft_id: draftId } } })

  const loadDraft = async (): Promise<Draft> => {
    const stored = storedDraftId()
    if (stored) {
      try {
        return await unwrap(api.GET('/api/admin/ontology/drafts/{draft_id}', draftPath(stored)))
      } catch (error) {
        if (!(error instanceof ApiError) || error.status !== 404) throw error
      }
    }
    const created = await unwrap(
      api.POST('/api/admin/ontology/drafts', { body: { name: 'Untitled ontology' } }),
    )
    storeDraftId(created.id)
    return created
  }

  return {
    load: async (): Promise<OntologyData> => {
      const draft = await loadDraft()
      const [collections, typeMap] = await Promise.all([
        unwrap(api.GET('/api/collections')).then(
          (body) => body.items,
          () => null,
        ),
        unwrap(api.GET('/api/graph/type-map')).catch(() => null),
      ])
      return { draft, collections, typeMap }
    },
    update: (draftId: string, body: DraftUpdate) =>
      unwrap(api.PUT('/api/admin/ontology/drafts/{draft_id}', { ...draftPath(draftId), body })),
    importText: (draftId: string, text: string) =>
      unwrap(
        api.POST('/api/admin/ontology/drafts/{draft_id}/import', {
          ...draftPath(draftId),
          body: { text },
        }),
      ),
    save: (draftId: string) =>
      unwrap(api.POST('/api/admin/ontology/drafts/{draft_id}/save', draftPath(draftId))),
    dryRun: (draft: Draft, entry: SampleEntry) =>
      unwrap(
        api.POST('/api/admin/ontology/dry-run', {
          body: {
            node_types: nodeTypes(draft),
            edge_types: edgeTypes(draft),
            collection_id: entry.collection_id,
            file_id: entry.file_id,
          },
        }),
      ),
    files: async (collectionId: string): Promise<CollectionFiles> => {
      const body = await unwrap(
        api.GET('/api/collections/{collection_id}/files', {
          params: { path: { collection_id: collectionId }, query: { limit: FILE_LIST_LIMIT } },
        }),
      )
      return {
        files: body.files.map((file) => ({ id: file.file_id, name: file.filename })),
        total: body.total,
      }
    },
  }
}

export type OntologyClient = ReturnType<typeof ontologyApi>
