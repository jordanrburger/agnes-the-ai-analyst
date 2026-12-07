import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { formatUsd } from '../../patterns/numberFormat'
import { publishable } from './model'

export type Draft = components['schemas']['OntologyDraftOut']
export type DraftUpdate = components['schemas']['OntologyDraftUpdate']
export type DryRun = components['schemas']['OntologyDryRunOut']
export type Collection = components['schemas']['CollectionOut']
export type TypeMap = components['schemas']['GraphTypeMapOut']
export type TypeDefs = Record<string, Record<string, unknown>>
export type Impact = components['schemas']['OntologyImpactOut']
export type CostEstimate = components['schemas']['OntologyCostOut']
export type Suggestion = components['schemas']['OntologySuggestionOut']

export interface StoredDryRun extends DryRun {
  collection_id: string
  file_id: string
  name: string
  answered: string[]
}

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
export const PROPOSAL_DOCUMENTS = 12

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

export function estimatedCost(cost: CostEstimate): string | null {
  return cost.estimated_cost_usd === null || cost.estimated_cost_usd === undefined
    ? null
    : `About ${formatUsd(cost.estimated_cost_usd)}`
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

export function storedDryRun(draft: Draft): StoredDryRun | null {
  const raw = draft.dry_run_results as Partial<StoredDryRun> | null | undefined
  if (!raw || !Array.isArray(raw.facts) || !raw.collection_id || !raw.file_id) return null
  return {
    collection_id: raw.collection_id,
    file_id: raw.file_id,
    name: raw.name ?? raw.file_id,
    facts: raw.facts,
    edges: raw.edges ?? [],
    not_captured: raw.not_captured ?? [],
    answered: raw.answered ?? [],
  }
}

function hasTypes(draft: Draft): boolean {
  return Object.keys(nodeTypes(draft)).length + Object.keys(edgeTypes(draft)).length > 0
}

export const NEW_DRAFT_NAME = 'Untitled ontology'

function hasWork(draft: Draft): boolean {
  return (
    hasTypes(draft) ||
    draft.name !== NEW_DRAFT_NAME ||
    !!draft.document_sample?.length ||
    !!draft.questions?.length
  )
}

export function pickDraft(drafts: Draft[], stored: string | null): Draft | null {
  const mine = drafts.find((draft) => draft.id === stored)
  if (mine && hasWork(mine)) return mine
  const waiting = drafts.find((draft) => draft.suggestions?.length)
  const automatic = drafts.find((draft) => !draft.created_by && hasTypes(draft))
  return waiting ?? automatic ?? mine ?? null
}

export function ontologyApi(api: ApiClient) {
  const draftPath = (draftId: string) => ({ params: { path: { draft_id: draftId } } })

  const getDraft = (id: string) =>
    unwrap(api.GET('/api/admin/ontology/drafts/{draft_id}', draftPath(id)))

  const loadDraft = async (): Promise<Draft> => {
    const drafts = await unwrap(api.GET('/api/admin/ontology/drafts'))
    const chosen = pickDraft(drafts, storedDraftId())
    if (chosen) {
      storeDraftId(chosen.id)
      return chosen
    }
    const created = await unwrap(
      api.POST('/api/admin/ontology/drafts', { body: { name: NEW_DRAFT_NAME } }),
    )
    storeDraftId(created.id)
    return created
  }

  return {
    getDraft,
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
    acceptSuggestion: (draftId: string, suggestionId: string) =>
      unwrap(
        api.POST('/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/accept', {
          params: { path: { draft_id: draftId, suggestion_id: suggestionId } },
        }),
      ),
    dismissSuggestion: (draftId: string, suggestionId: string) =>
      unwrap(
        api.POST('/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/dismiss', {
          params: { path: { draft_id: draftId, suggestion_id: suggestionId } },
        }),
      ),
    restoreSuggestion: (draftId: string, suggestionId: string) =>
      unwrap(
        api.POST('/api/admin/ontology/drafts/{draft_id}/suggestions/{suggestion_id}/restore', {
          params: { path: { draft_id: draftId, suggestion_id: suggestionId } },
        }),
      ),
    save: (draftId: string) =>
      unwrap(api.POST('/api/admin/ontology/drafts/{draft_id}/save', draftPath(draftId))),
    dryRun: (draft: Draft, entry: SampleEntry) =>
      unwrap(
        api.POST('/api/admin/ontology/dry-run', {
          body: {
            node_types: publishable(nodeTypes(draft)),
            edge_types: publishable(edgeTypes(draft)),
            collection_id: entry.collection_id,
            file_id: entry.file_id,
          },
        }),
      ),
    propose: (draftId: string, replace: boolean) =>
      unwrap(
        api.POST('/api/admin/ontology/drafts/{draft_id}/propose', {
          ...draftPath(draftId),
          body: { use_draft_sample: true, replace, sample_size: PROPOSAL_DOCUMENTS },
        }),
      ),
    impact: async (draftId: string): Promise<Impact> => {
      const draft = await unwrap(
        api.GET('/api/admin/ontology/drafts/{draft_id}', {
          params: { path: { draft_id: draftId }, query: { include_impact: true } },
        }),
      )
      if (!draft.impact) throw new Error('The price estimate is not available.')
      return draft.impact
    },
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
