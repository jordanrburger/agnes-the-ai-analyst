import { Select, type SelectItem } from '@keboola/design'
import {
  ExclusiveFacetFilter,
  FacetFilter,
  type ExclusiveFacet,
  type ExclusiveFacetOptionTone,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import type { ScheduleRow, ScheduleShowFilter, ScheduleSort } from './types'

const SORT_OPTIONS: SelectItem[] = [
  { value: 'next_asc', label: 'Next run, soonest' },
  { value: 'last_desc', label: 'Last run, most recent' },
  { value: 'name_asc', label: 'Name, A–Z' },
  { value: 'agent_asc', label: 'Agent, A–Z' },
]

function runStatus(s: ScheduleRow): string | undefined {
  return s.last_run?.status
}

const SHOW_ORDER: {
  value: Exclude<ScheduleShowFilter, 'all'>
  label: string
  tone: ExclusiveFacetOptionTone
  count: (rows: ScheduleRow[]) => number
}[] = [
  {
    value: 'attention',
    label: 'Needs you',
    tone: 'warn',
    count: (rows) => rows.filter((s) => s.attention_count > 0).length,
  },
  {
    value: 'failed',
    label: 'Failed last time',
    tone: 'danger',
    count: (rows) => rows.filter((s) => runStatus(s) === 'failed').length,
  },
  {
    value: 'running',
    label: 'Running or queued',
    tone: 'muted',
    count: (rows) => rows.filter((s) => ['running', 'queued'].includes(runStatus(s) ?? '')).length,
  },
  {
    value: 'succeeded',
    label: 'Succeeded',
    tone: 'success',
    count: (rows) => rows.filter((s) => runStatus(s) === 'succeeded').length,
  },
  {
    value: 'paused',
    label: 'Paused',
    tone: 'muted',
    count: (rows) => rows.filter((s) => !s.enabled).length,
  },
  {
    value: 'draft',
    label: 'Held by a draft agent',
    tone: 'muted',
    count: (rows) => rows.filter((s) => s.agent_is_draft).length,
  },
  {
    value: 'never',
    label: "Hasn't run yet",
    tone: 'muted',
    count: (rows) => rows.filter((s) => !s.last_run && !s.last_dispatch_status).length,
  },
  {
    value: 'connection',
    label: 'Connection expired',
    tone: 'warn',
    count: (rows) => rows.filter((s) => s.connection_issues.length > 0).length,
  },
]

const AGENT_FACET: Facet<ScheduleRow> = {
  key: 'agent',
  label: 'Agent',
  multi: true,
  values: (s) => [s.agent_name || s.agent_slug || s.agent_id],
}

export interface ScheduleFilterBarProps {
  schedules: ScheduleRow[]
  show: ScheduleShowFilter
  onShowChange: (show: ScheduleShowFilter) => void
  agentSelection: readonly string[]
  onAgentSelectionChange: (values: readonly string[]) => void
  sort: ScheduleSort
  onSortChange: (sort: ScheduleSort) => void
}

export function ScheduleFilterBar({
  schedules,
  show,
  onShowChange,
  agentSelection,
  onAgentSelectionChange,
  sort,
  onSortChange,
}: ScheduleFilterBarProps) {
  const distinctAgents = new Set(schedules.map((s) => s.agent_id)).size

  const showFacet: ExclusiveFacet = {
    key: 'show',
    label: 'Schedule counts — filter by status',
    defaultValue: 'all',
    options: [
      { value: 'all', label: 'All', count: schedules.length },
      ...SHOW_ORDER.map((o) => ({
        value: o.value,
        label: o.label,
        tone: o.tone,
        count: o.count(schedules),
        disabled: show !== o.value && o.count(schedules) === 0,
      })),
    ],
  }

  return (
    <div className="act-filterbar">
      <ExclusiveFacetFilter
        variant="cards"
        facet={showFacet}
        value={show}
        onChange={(next) => onShowChange(next as ScheduleShowFilter)}
      />
      {distinctAgents > 1 ? (
        <FacetFilter
          label="Agent"
          facets={[AGENT_FACET]}
          rows={schedules}
          selection={{ agent: agentSelection } as FacetSelection}
          onChange={(next) => onAgentSelectionChange(next.agent ?? [])}
        />
      ) : null}
      <Select
        className="act-sort-select"
        aria-label="Sort schedules"
        sizing="small"
        items={SORT_OPTIONS}
        value={sort}
        onValueChange={(value) => onSortChange(value as ScheduleSort)}
      />
    </div>
  )
}
