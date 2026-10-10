import type { Facet, FacetSelection } from '../../patterns'
import { applyFacets } from '../../patterns/facets'
import type {
  LayerFacet,
  LayerMetric,
  LayerModel,
  LayerSort,
  LayerTab,
  LayerTerm,
  SemanticLayerList,
} from './types'

type FacetSource = { facet_model?: string; facet_domain?: string; facet_source?: string }

function facetRaw(key: string, row: FacetSource): string {
  if (key === 'model') return row.facet_model ?? ''
  if (key === 'domain') return row.facet_domain ?? ''
  if (key === 'source') return row.facet_source ?? ''
  return ''
}

export function layerFacets<T>(facets: LayerFacet[], source: (row: T) => FacetSource): Facet<T>[] {
  return facets.map((f) => {
    const repeated = new Set(
      f.options.map((o) => o.label).filter((l, i, all) => all.indexOf(l) !== i),
    )
    const labels = new Map(
      f.options.map((o) => [o.value, repeated.has(o.label) ? `${o.label} (${o.value})` : o.label]),
    )
    return {
      key: f.key,
      label: f.label,
      options: [...labels.values()],
      values: (row: T) => {
        const raw = facetRaw(f.key, source(row))
        return raw === '' ? [] : [labels.get(raw) ?? raw]
      },
    }
  })
}

const modelFacetSource = (m: LayerModel): FacetSource => ({
  facet_model: m.slug,
  facet_domain: '',
  facet_source: m.source ?? 'manual',
})

const has = (text: string | null | undefined, term: string) =>
  (text ?? '').toLowerCase().includes(term)

export const modelMatches = (m: LayerModel, term: string) => {
  const t = term.trim().toLowerCase()
  return has(m.name, t) || has(m.description, t)
}

export const metricMatches = (m: LayerMetric, term: string) => {
  const t = term.trim().toLowerCase()
  return [m.name, m.display_name, m.description_text, ...m.synonyms].some((v) => has(v, t))
}

export const termMatches = (g: LayerTerm, term: string) => {
  const t = term.trim().toLowerCase()
  return [g.term, g.definition_text, g.defined_in_label, ...g.see_also.map((s) => s.label)].some(
    (v) => has(v, t),
  )
}

export const metricName = (m: LayerMetric) => m.display_name || m.name

function sorted<T>(rows: T[], name: (row: T) => string, sort: LayerSort): T[] {
  const dir = sort === 'name_desc' ? -1 : 1
  return [...rows].sort((a, b) => dir * name(a).toLowerCase().localeCompare(name(b).toLowerCase()))
}

export interface LayerLists {
  models: LayerModel[]
  metrics: LayerMetric[]
  glossary: LayerTerm[]
  modelFacets: Facet<LayerModel>[]
  metricFacets: Facet<LayerMetric>[]
  termFacets: Facet<LayerTerm>[]
}

export function layerLists(data: SemanticLayerList, sort: LayerSort): LayerLists {
  return {
    models: sorted(data.models, (m) => m.name, sort),
    metrics: sorted(data.metrics, metricName, sort),
    glossary: sorted(data.glossary, (g) => g.term, sort),
    modelFacets: layerFacets(data.facets, modelFacetSource),
    metricFacets: layerFacets(data.facets, (m: LayerMetric) => m),
    termFacets: layerFacets(data.facets, (g: LayerTerm) => ({ ...g, facet_domain: '' })),
  }
}

export function matchCounts(
  lists: LayerLists,
  q: string,
  selection: FacetSelection,
): Record<LayerTab, number> {
  const term = q.trim()
  const narrow = <T>(rows: T[], matches: (r: T, t: string) => boolean, facets: Facet<T>[]) =>
    applyFacets(term ? rows.filter((r) => matches(r, term)) : rows, facets, selection).length
  return {
    models: narrow(lists.models, modelMatches, lists.modelFacets),
    all_metrics: narrow(lists.metrics, metricMatches, lists.metricFacets),
    all_glossary: narrow(lists.glossary, termMatches, lists.termFacets),
  }
}
