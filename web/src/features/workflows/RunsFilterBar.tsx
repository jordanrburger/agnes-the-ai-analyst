import {
  FacetChips,
  FacetFilter,
  Segmented,
  useFacetMenu,
  type Facet,
  type FacetSelection,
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
}: {
  filters: RunFilters
  onChange: (next: RunFilters) => void
}) {
  const menu = useFacetMenu()
  const selection: FacetSelection = { status: filters.groups }
  const change = (next: FacetSelection) =>
    onChange({
      ...filters,
      groups: RUN_GROUPS.filter((group) => (next.status ?? []).includes(group)),
    })
  return (
    <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
      <Segmented
        type="single"
        size="small"
        aria-label="Runs to show"
        value={filters.view}
        onValueChange={(value) => {
          if (value) onChange({ ...filters, view: value as RunView })
        }}
      >
        {RUN_VIEWS.map((view) => (
          <Segmented.Item key={view.value} value={view.value}>
            {view.label}
          </Segmented.Item>
        ))}
      </Segmented>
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
