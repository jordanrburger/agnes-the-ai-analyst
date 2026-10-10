import { FacetChips, FacetFilter, type FacetMenu } from './FacetFilter'
import type { Facet, FacetSelection } from './facets'

export interface ListFacets<T> {
  label: string
  list: Facet<T>[]
  selection: FacetSelection
  onChange: (s: FacetSelection) => void
}

export function FacetMenuControl<T>({
  facets,
  rows,
  menu,
  trigger,
}: {
  facets: ListFacets<T>
  rows: T[]
  menu: FacetMenu
  trigger?: 'filter' | 'icon'
}) {
  return (
    <FacetFilter
      label={facets.label}
      facets={facets.list}
      rows={rows}
      selection={facets.selection}
      onChange={facets.onChange}
      menu={menu}
      trigger={trigger}
    />
  )
}

export function FacetChipRow<T>({ facets, menu }: { facets: ListFacets<T>; menu: FacetMenu }) {
  return (
    <FacetChips
      facets={facets.list}
      selection={facets.selection}
      onChange={facets.onChange}
      onEdit={menu.openAt}
    />
  )
}
