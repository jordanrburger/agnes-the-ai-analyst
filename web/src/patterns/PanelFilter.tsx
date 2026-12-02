import { SearchInput } from '@keboola/design'
import type { ReactElement } from 'react'
import type { IconButton } from './IconButton'
import { DisplayMenu, type DisplayMenuProps } from './DisplayMenu'
import { FacetChips, FacetFilter, useFacetMenu } from './FacetFilter'
import type { Facet, FacetSelection } from './facets'
import './PanelFilter.css'

export interface PanelFilterProps<T> {
  search?: {
    label: string
    value: string
    onChange: (value: string) => void
    placeholder?: string
  }
  filter?: {
    label: string
    facets: Facet<T>[]
    rows: T[]
    selection: FacetSelection
    onChange: (next: FacetSelection) => void
    counts?: boolean
  }
  display?: Omit<DisplayMenuProps, 'compact'>
  tool?: ReactElement<typeof IconButton>
}

export function PanelFilter<T>({ search, filter, display, tool }: PanelFilterProps<T>) {
  const menu = useFacetMenu()
  const applied = filter
    ? Object.values(filter.selection).some((values) => values && values.length > 0)
    : false
  const chips =
    filter && applied ? (
      <FacetChips
        facets={filter.facets}
        selection={filter.selection}
        onChange={filter.onChange}
        onEdit={(key) => menu.openAt(key)}
      />
    ) : null
  return (
    <div className="panel-filter">
      <div className="panel-filter__row">
        {search ? (
          <SearchInput
            type="search"
            className="panel-filter__search"
            placeholder={search.placeholder ?? search.label}
            aria-label={search.label}
            autoComplete="off"
            value={search.value}
            disableDebounce
            allowClear
            onValueChange={search.onChange}
          />
        ) : (
          <div className="panel-filter__chips">{chips}</div>
        )}
        {filter && (
          <FacetFilter
            label={filter.label}
            facets={filter.facets}
            rows={filter.rows}
            selection={filter.selection}
            onChange={filter.onChange}
            menu={menu}
            counts={filter.counts ?? true}
            trigger="icon"
          />
        )}
        {display && <DisplayMenu {...display} compact />}
        {tool}
      </div>
      {search && chips}
    </div>
  )
}
