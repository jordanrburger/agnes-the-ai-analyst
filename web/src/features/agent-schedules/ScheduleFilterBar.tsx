import { Select, type SelectItem } from '@keboola/design'
import {
  ExclusiveFacetFilter,
  type ExclusiveFacet,
  type ExclusiveFacetOptionTone,
} from '../../patterns'
import { applyShow } from './filters'
import type { ScheduleRow, ScheduleShowFilter, ScheduleSort } from './types'

const SORT_OPTIONS: SelectItem[] = [
  { value: 'next_asc', label: 'Next run, soonest' },
  { value: 'last_desc', label: 'Last run, most recent' },
  { value: 'name_asc', label: 'Name, A–Z' },
  { value: 'agent_asc', label: 'Agent, A–Z' },
]

const SHOW_ORDER: {
  value: Exclude<ScheduleShowFilter, 'all'>
  label: string
  tone: ExclusiveFacetOptionTone
}[] = [
  {
    value: 'attention',
    label: 'Needs you',
    tone: 'warn',
  },
  {
    value: 'failed',
    label: 'Failed last time',
    tone: 'danger',
  },
  {
    value: 'running',
    label: 'Running or queued',
    tone: 'muted',
  },
  {
    value: 'succeeded',
    label: 'Succeeded',
    tone: 'success',
  },
  {
    value: 'paused',
    label: 'Paused',
    tone: 'muted',
  },
  {
    value: 'draft',
    label: 'Held by a draft agent',
    tone: 'muted',
  },
  {
    value: 'never',
    label: "Hasn't run yet",
    tone: 'muted',
  },
  {
    value: 'connection',
    label: 'Connection expired',
    tone: 'warn',
  },
]

const ALL_AGENTS = '__all__'

function agentItems(schedules: ScheduleRow[]): SelectItem[] {
  const labels = new Map<string, string>()
  for (const s of schedules) {
    if (!labels.has(s.agent_id)) labels.set(s.agent_id, s.agent_name || s.agent_slug || s.agent_id)
  }
  const agents = [...labels].map(([value, label]) => ({ value, label }))
  agents.sort((a, b) => a.label.localeCompare(b.label))
  return [{ value: ALL_AGENTS, label: 'All agents' }, ...agents]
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
      ...SHOW_ORDER.filter(
        (o) =>
          o.value !== 'connection' ||
          show === 'connection' ||
          applyShow(schedules, o.value).length > 0,
      ).map((o) => {
        const count = applyShow(schedules, o.value).length
        return {
          value: o.value,
          label: o.label,
          tone: o.tone,
          count,
          disabled: show !== o.value && count === 0,
        }
      }),
    ],
  }

  return (
    <>
      {distinctAgents > 1 ? (
        <div className="tw:w-56">
          <Select
            aria-label="Filter by agent"
            sizing="medium"
            items={agentItems(schedules)}
            value={agentSelection[0] ?? ALL_AGENTS}
            onValueChange={(value) =>
              onAgentSelectionChange(value === ALL_AGENTS ? [] : [value as string])
            }
          />
        </div>
      ) : null}
      <div className="tw:ml-auto tw:w-56">
        <Select
          aria-label="Sort schedules"
          sizing="medium"
          items={SORT_OPTIONS}
          value={sort}
          onValueChange={(value) => onSortChange(value as ScheduleSort)}
        />
      </div>
      <div className="tw:order-last tw:basis-full">
        <ExclusiveFacetFilter
          variant="cards"
          facet={showFacet}
          value={show}
          onChange={(next) => onShowChange(next as ScheduleShowFilter)}
        />
      </div>
    </>
  )
}
