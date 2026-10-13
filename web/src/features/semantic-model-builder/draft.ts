import type { components } from '../../api/schema'

export type FieldDraft = components['schemas']['DatasetFieldDraft']
export type DatasetDraft = components['schemas']['DatasetDraft']
export type MetricDraft = components['schemas']['MetricDraft']
export type ModelPatch = components['schemas']['SemanticModelPatch']
export type TurnResponse = components['schemas']['SemanticModelTurnResponse']
export type ApplyResult = components['schemas']['SemanticModelApplyResult']

export interface ModelDraft {
  name: string
  description: string
  datasets: DatasetDraft[]
  metrics: MetricDraft[]
}

const SPEC_VERSION = '0.2.0.dev0'

export const EMPTY_DRAFT: ModelDraft = { name: '', description: '', datasets: [], metrics: [] }

export function emptyField(): FieldDraft {
  return { name: '', datatype: '', description: '', is_time: false, is_primary_key: false }
}

export function emptyDataset(): DatasetDraft {
  return { name: '', source: '', description: '', fields: [] }
}

export function emptyMetric(): MetricDraft {
  return { name: '', expression: '', dialect: 'ANSI_SQL', description: '' }
}

function completeDataset(item: Partial<DatasetDraft>, base?: DatasetDraft): DatasetDraft {
  return {
    ...(base ?? emptyDataset()),
    ...item,
    fields: item.fields
      ? item.fields.map((field) => ({ ...emptyField(), ...field }))
      : (base?.fields ?? []),
  }
}

function completeMetric(item: Partial<MetricDraft>, base?: MetricDraft): MetricDraft {
  return { ...(base ?? emptyMetric()), ...item }
}

export function keyedUpsert<T extends { name: string }>(
  current: T[],
  incoming: Partial<T>[],
  complete: (item: Partial<T>, base?: T) => T,
): T[] {
  const next = [...current]
  for (const item of incoming) {
    const index = item.name ? next.findIndex((row) => row.name === item.name) : -1
    if (index >= 0) next[index] = complete(item, next[index])
    else next.push(complete(item))
  }
  return next
}

export function applyPatch(draft: ModelDraft, patch: ModelPatch, sent: ModelDraft): ModelDraft {
  const next = { ...draft }
  if (patch.name != null && draft.name === sent.name) next.name = patch.name
  if (patch.description != null && draft.description === sent.description)
    next.description = patch.description
  if (patch.datasets)
    next.datasets = keyedUpsert(draft.datasets, patch.datasets, completeDataset)
  if (patch.metrics) next.metrics = keyedUpsert(draft.metrics, patch.metrics, completeMetric)
  return next
}

export function documentObject(draft: ModelDraft) {
  const model: Record<string, unknown> = { name: draft.name || 'untitled' }
  if (draft.description) model.description = draft.description
  model.datasets = draft.datasets
    .filter((dataset) => dataset.name)
    .map((dataset) => {
      const named = (dataset.fields ?? []).filter((field) => field.name)
      const out: Record<string, unknown> = {
        name: dataset.name,
        source: dataset.source || '',
        fields: named.map((field) => {
          const column: Record<string, unknown> = {
            name: field.name,
            datatype: field.datatype || 'String',
            expression: { dialects: [{ dialect: 'ANSI_SQL', expression: field.name }] },
          }
          if (field.description) column.description = field.description
          if (field.is_time) column.dimension = { is_time: true }
          return column
        }),
      }
      const primaryKey = named.filter((field) => field.is_primary_key).map((field) => field.name)
      if (primaryKey.length) out.primary_key = primaryKey
      if (dataset.description) out.description = dataset.description
      return out
    })
  const metrics = draft.metrics
    .filter((metric) => metric.name && metric.expression)
    .map((metric) => {
      const out: Record<string, unknown> = {
        name: metric.name,
        expression: {
          dialects: [{ dialect: metric.dialect || 'ANSI_SQL', expression: metric.expression }],
        },
      }
      if (metric.description) out.description = metric.description
      return out
    })
  if (metrics.length) model.metrics = metrics
  return { version: SPEC_VERSION, semantic_model: [model] }
}

export function documentText(draft: ModelDraft): string {
  return JSON.stringify(documentObject(draft), null, 2)
}

export function isSubmittable(draft: ModelDraft): boolean {
  return Boolean(draft.name) && draft.datasets.some((dataset) => dataset.name)
}

export function isDirty(draft: ModelDraft): boolean {
  return Boolean(draft.name || draft.description || draft.datasets.length || draft.metrics.length)
}
