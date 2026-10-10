import type { components } from '../../api/schema'

export type SemanticLayerList = components['schemas']['SemanticLayerList']
export type LayerModel = components['schemas']['SemanticLayerModel']
export type LayerMetric = components['schemas']['SemanticLayerMetric']
export type LayerTerm = components['schemas']['SemanticLayerGlossaryTerm']
export type LayerFacet = components['schemas']['SemanticLayerFacet']

export const LAYER_TABS = ['models', 'all_metrics', 'all_glossary'] as const
export type LayerTab = (typeof LAYER_TABS)[number]

export const LAYER_SORTS = ['name_asc', 'name_desc'] as const
export type LayerSort = (typeof LAYER_SORTS)[number]

export interface LayerSearch {
  tab?: LayerTab
  q?: string
  sort?: LayerSort
  source_ref?: string
  from_chat?: string
}

export type LayerRow =
  | { kind: 'model'; key: string; model: LayerModel }
  | { kind: 'metric'; key: string; metric: LayerMetric }
  | { kind: 'term'; key: string; term: LayerTerm }
