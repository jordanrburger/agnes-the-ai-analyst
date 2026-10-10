import { ExclusiveFacetFilter } from '../../patterns'
import { OWNER_FACET, STATE_FACET } from './state'
import type { OwnerFacet, QuerySearch, StateFacet } from './types'

export interface QueryFiltersProps {
  search: QuerySearch
  onChange: (patch: QuerySearch) => void
}

export function QueryFilters({ search, onChange }: QueryFiltersProps) {
  return (
    <>
      <ExclusiveFacetFilter
        facet={OWNER_FACET}
        value={search.owner ?? 'all'}
        onChange={(next) =>
          onChange({ owner: next === 'all' ? undefined : (next as Exclude<OwnerFacet, 'all'>) })
        }
      />
      <ExclusiveFacetFilter
        facet={STATE_FACET}
        value={search.state ?? 'all'}
        onChange={(next) =>
          onChange({ state: next === 'all' ? undefined : (next as Exclude<StateFacet, 'all'>) })
        }
      />
    </>
  )
}
