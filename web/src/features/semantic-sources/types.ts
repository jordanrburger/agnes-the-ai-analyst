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
