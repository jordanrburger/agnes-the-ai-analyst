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

export type Collection = 'all' | 'mine' | 'shared' | 'watching' | 'agents' | 'trash' | 'instance'
export type SortKey = 'updated' | 'created' | 'title' | 'opens'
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
  sort?: SortKey
  live?: boolean
}

export type LayoutMode = 'wide' | 'medium' | 'narrow'
export type InspectorPresentation = 'inline' | 'sheet' | 'fullscreen'

export interface RowActions {
  onSelect: (id: string) => void
  onOpen: (row: ArtifactRowData) => void
  onWatch: (row: ArtifactRowData) => void
  onCopyLink: (row: ArtifactRowData) => void
  onTopic: (topic: string) => void
}

export interface ArtifactPatch {
  status?: 'draft' | 'final'
  chat_enabled?: boolean
  readership_enabled?: boolean
  comments_open?: boolean
  comments_visible?: boolean
}

export type AccessLabel = NonNullable<ArtifactRowData['access_label']>

export type ArtifactCapabilitiesData = components['schemas']['ArtifactCapabilities']
