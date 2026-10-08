export function modelHref(slug: string, tab: string, modelId?: string): string {
  const qs = modelId ? `&model_id=${encodeURIComponent(modelId)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}?tab=${encodeURIComponent(tab)}${qs}`
}

export function datasetObjectHref(slug: string, datasetName: string, modelId?: string): string {
  const qs = modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}/dataset:${encodeURIComponent(datasetName)}${qs}`
}

export function modelRootHref(slug: string, modelId?: string): string {
  const qs = modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''
  return `/semantic-layer/${encodeURIComponent(slug)}${qs}`
}
