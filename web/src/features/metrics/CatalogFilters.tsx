import { Select, type SelectItem } from '@keboola/design'
import { ExclusiveFacetFilter } from '../../patterns'
import { APPROVAL_FACET, OWNER_FACET } from './state'
import type { ApprovalFacet, CatalogSearch, MetricCatalog, OwnerFacet } from './types'

const ANY = '__any__'
const DIRECT = '__direct__'

function items(label: string, counts: Record<string, number> | undefined, current?: string) {
  const values = Object.entries(counts ?? {})
  if (current && !values.some(([value]) => value === current)) values.push([current, 0])
  const rows: SelectItem[] = values.map(([value, count]) => ({
    value,
    label: `${value} (${count})`,
  }))
  return [{ value: ANY, label: label } as SelectItem, ...rows]
}

export interface CatalogFiltersProps {
  search: CatalogSearch
  facets: MetricCatalog['facets']
  governance: boolean
  onChange: (patch: CatalogSearch) => void
}

export function CatalogFilters({ search, facets, governance, onChange }: CatalogFiltersProps) {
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
      <div className="tw:w-56">
        <Select
          aria-label="Filter by domain"
          sizing="medium"
          items={items('All domains', facets?.domain, search.domain)}
          value={search.domain ?? ANY}
          onValueChange={(value) => onChange({ domain: value === ANY ? undefined : String(value) })}
        />
      </div>
      <div className="tw:w-56">
        <Select
          aria-label="Filter by model"
          sizing="medium"
          items={[
            ...items('All models', facets?.model, search.model),
            ...(facets?.no_model?.count || search.no_model
              ? [{ value: DIRECT, label: `Defined directly (${facets?.no_model?.count ?? 0})` }]
              : []),
          ]}
          value={search.no_model ? DIRECT : (search.model ?? ANY)}
          onValueChange={(value) =>
            onChange({
              model: value === ANY || value === DIRECT ? undefined : String(value),
              no_model: value === DIRECT ? true : undefined,
            })
          }
        />
      </div>
      <div className="tw:w-56">
        <Select
          aria-label="Filter by source"
          sizing="medium"
          items={items('All sources', facets?.source, search.source)}
          value={search.source ?? ANY}
          onValueChange={(value) => onChange({ source: value === ANY ? undefined : String(value) })}
        />
      </div>
    </>
  )
}
