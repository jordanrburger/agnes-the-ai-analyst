import type { components, operations } from '../../api/schema'

export type ArtifactRowData = components['schemas']['ArtifactListItem']
export type ArtifactDetailData = components['schemas']['ArtifactDetail']
export type ArtifactListPage = components['schemas']['ArtifactListResponse']
export type Facets = components['schemas']['ArtifactFacetsResponse']
export type PreviewState = components['schemas']['UiPreviewState']
export type PreviewFeedback = components['schemas']['MyFeedback']
export type ArtifactWatchData = components['schemas']['ArtifactWatch']

export type ListQuery = NonNullable<
  operations['list_artifacts_api_artifacts_get']['parameters']['query']
>
export type FacetQuery = NonNullable<
  operations['list_facets_api_artifacts_facets_get']['parameters']['query']
>

export type Collection = 'all' | 'mine' | 'shared' | 'watching' | 'agents' | 'trash'
export type StatusFilter = 'all' | 'final' | 'draft'

export interface PreviewSearch {
  view?: Collection
  status?: StatusFilter
  q?: string
  topic?: string
  owner?: string
  agent?: string
  label?: string
  sel?: string
}

export type AccessLabel = NonNullable<ArtifactRowData['access_label']>
