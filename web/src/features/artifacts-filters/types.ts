import type { components, operations } from '../../api/schema'
import type { DataAppRow } from '../data-apps-index/types'

export type ArtifactRowData = Omit<
  components['schemas']['ArtifactListItem'],
  'verifiable_numbers'
> & {
  verifiable_numbers?: number
  app?: DataAppRow
  workflow?: components['schemas']['WorkflowListItem']
}
export type ArtifactListPage = components['schemas']['ArtifactListResponse']
export type Facets = components['schemas']['ArtifactFacetsResponse']
export type ArtifactWatchData = components['schemas']['ArtifactWatch']

export type ListQuery = NonNullable<
  operations['list_artifacts_api_artifacts_get']['parameters']['query']
>
export type FacetQuery = NonNullable<
  operations['list_facets_api_artifacts_facets_get']['parameters']['query']
>

export interface ArtifactPatch {
  status?: 'draft' | 'final'
  chat_enabled?: boolean
  readership_enabled?: boolean
  comments_open?: boolean
  comments_visible?: boolean
}
