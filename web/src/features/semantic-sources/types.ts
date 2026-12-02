import type { components } from '../../api/schema'

export type SemanticSource = components['schemas']['SemanticSourceSummary']
export type CreateSemanticSourceRequest = components['schemas']['SemanticSourceCreate']
export type UpdateSemanticSourceRequest = components['schemas']['SemanticSourceUpdate']
export type SemanticSourceSyncReport = components['schemas']['SemanticSourceSyncReport']

export type SemanticSourceKind = 'git' | 'upload' | 'connection'
export type SemanticSourceAdapter =
  | 'snowflake_semantic'
  | 'databricks_metric_views'
  | 'keboola_metastore'

export type SemanticSourcePreview = components['schemas']['SemanticSourcePreview']
export type SemanticPreviewModel = components['schemas']['SemanticPreviewModel']
export type SemanticPreviewRequest = components['schemas']['SemanticSourcePreviewRequest']

export type ObjectKind = 'datasets' | 'fields' | 'metrics' | 'relationships' | 'glossary'

export interface ModelSettings {
  include_models: string[] | null
  exclude_models: string[]
  exclude_objects: Record<string, Partial<Record<ObjectKind, string[]>>>
  sync_interval_hours: number
}
