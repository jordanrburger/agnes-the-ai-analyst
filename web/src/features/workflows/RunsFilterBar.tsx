import {
  FacetChips,
  FacetFilter,
  ViewTabs,
  useFacetMenu,
  type Facet,
  type FacetSelection,
  type ViewTab,
} from '../../patterns'
import {
  GROUP_LABEL,
  RUN_GROUPS,
  RUN_VIEWS,
  type RunFilters,
  type RunGroup,
  type RunView,
} from './runsFilter'
import type { WorkflowRun } from './types'

const STATUS_FACET: Facet<WorkflowRun> = {
  key: 'status',
  label: 'Status',
  values: () => [],
  options: RUN_GROUPS,
  order: RUN_GROUPS,
  display: (value) => GROUP_LABEL[value as RunGroup] ?? value,
}

const FACETS = [STATUS_FACET]
const NO_ROWS: WorkflowRun[] = []

export function RunsFilterBar({
  filters,
  onChange,
  hrefFor,
}: {
  filters: RunFilters
  onChange: (next: RunFilters) => void
  hrefFor: (next: RunFilters) => string
}) {
  const menu = useFacetMenu()
  const selection: FacetSelection = { status: filters.groups }
  const change = (next: FacetSelection) =>
    onChange({
      ...filters,
      groups: RUN_GROUPS.filter((group) => (next.status ?? []).includes(group)),
    })
  const views: ViewTab[] = RUN_VIEWS.map((view) => ({
    id: view.value,
    label: view.label,
    href: hrefFor({ ...filters, view: view.value }),
  }))
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <ViewTabs
        views={views}
        activeId={filters.view}
        onSelect={(id) => onChange({ ...filters, view: id as RunView })}
      />
      <FacetFilter
        label="Filter runs"
        facets={FACETS}
        rows={NO_ROWS}
        selection={selection}
        onChange={change}
        menu={menu}
        counts={false}
      />
      <FacetChips facets={FACETS} selection={selection} onChange={change} onEdit={menu.openAt} />
    </div>
  )
}
