import type { components } from '../../api/schema'

export type SemanticObjectDetail = components['schemas']['SemanticObjectDetail']
export type SemanticAiContext = components['schemas']['SemanticAiContext']
export type SemanticFieldRow = components['schemas']['SemanticFieldRow']
export type SemanticDatasetDetail = components['schemas']['SemanticDatasetDetail']
export type SemanticMetricDetail = components['schemas']['SemanticMetricDetail']
export type SemanticRelationshipDetail = components['schemas']['SemanticRelationshipDetail']
export type SemanticConstraintDetail = components['schemas']['SemanticConstraintDetail']
export type SemanticGlossaryDetail = components['schemas']['SemanticGlossaryDetail']

export interface ObjectDetailSearch {
  model_id?: string
}
