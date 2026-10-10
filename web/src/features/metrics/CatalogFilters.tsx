import { ExclusiveFacetFilter, FacetFilter, type Facet, type FacetSelection } from '../../patterns'
import { APPROVAL_FACET, OWNER_FACET } from './state'
import type { ApprovalFacet, CatalogSearch, MetricCatalog, MetricRow, OwnerFacet } from './types'

export const DIRECT_LABEL = 'Defined directly'

export function metricFacets(
  facets: MetricCatalog['facets'],
  search: CatalogSearch,
): Facet<MetricRow>[] {
  const keep = (counts: Record<string, number> | undefined, selected?: string[]) => [
    ...Object.keys(counts ?? {}),
    ...(selected ?? []),
  ]
  return [
    {
      key: 'model',
      label: 'Model',
      values: (row) => (row.model?.slug ? [row.model.slug] : []),
      options: keep(facets?.model, search.model),
    },
    {
      key: 'definition',
      label: 'Definition',
      values: (row) => (row.model?.slug ? [] : [DIRECT_LABEL]),
      options: facets?.no_model?.count || search.no_model ? [DIRECT_LABEL] : [],
    },
    {
      key: 'domain',
      label: 'Domain',
      values: (row) => (row.domain ? [row.domain] : []),
      options: keep(facets?.domain, search.domain),
    },
    {
      key: 'source',
      label: 'Source',
      values: (row) => (row.source ? [row.source] : []),
      options: keep(facets?.source, search.source),
    },
  ]
}

export function facetSelection(search: CatalogSearch): FacetSelection {
  return {
    model: search.model ?? [],
    definition: search.no_model ? [DIRECT_LABEL] : [],
    domain: search.domain ?? [],
    source: search.source ?? [],
  }
}

export function searchPatch(selection: FacetSelection): CatalogSearch {
  const list = (values: readonly string[] | undefined) =>
    values && values.length > 0 ? [...values] : undefined
  return {
    model: list(selection.model),
    no_model: (selection.definition ?? []).includes(DIRECT_LABEL) ? true : undefined,
    domain: list(selection.domain),
    source: list(selection.source),
  }
}

export interface CatalogFiltersProps {
  search: CatalogSearch
  facets: MetricCatalog['facets']
  rows: MetricRow[]
  governance: boolean
  onChange: (patch: CatalogSearch) => void
}

export function CatalogFilters({
  search,
  facets,
  rows,
  governance,
  onChange,
}: CatalogFiltersProps) {
  return (
    <>
      {governance && (
        <ExclusiveFacetFilter
          facet={OWNER_FACET}
          value={search.owner ?? 'all'}
          onChange={(next) =>
            onChange({ owner: next === 'all' ? undefined : (next as Exclude<OwnerFacet, 'all'>) })
          }
        />
      )}
      {governance && (
        <ExclusiveFacetFilter
          facet={APPROVAL_FACET}
          value={search.approval ?? 'all'}
          onChange={(next) =>
            onChange({
              approval: next === 'all' ? undefined : (next as Exclude<ApprovalFacet, 'all'>),
            })
          }
        />
      )}
      <FacetFilter<MetricRow>
        label="Filter metrics"
        facets={metricFacets(facets, search)}
        rows={rows}
        selection={facetSelection(search)}
        onChange={(selection) => onChange(searchPatch(selection))}
      />
    </>
  )
}
