import { Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  matchesAllTerms,
  PanelFilter,
  QUICK_FILTER_THRESHOLD,
  StateView,
} from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { cadenceWords } from '../agent-schedules/cadence'
import type { ScheduleRow } from '../agent-schedules/types'
import { useScheduleActions } from '../agent-schedules/useScheduleActions'
import { SchedulesList } from '../agent-conversation/SchedulesList'
import { sortSchedules } from '../agents-list/agentParts'
import { PanelCard } from './PanelCard'

const cadenceOf = (s: ScheduleRow) =>
  cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone)

export function ScheduleCard({
  slug,
  schedules,
  client,
  onChanged,
  manage,
  runsAvailable,
  editHref,
}: {
  slug: string
  schedules: ScheduleRow[]
  client: AgentSchedulesApi
  onChanged: () => void
  manage: boolean
  runsAvailable: boolean
  editHref?: string
}) {
  const queryClient = useQueryClient()
  const [query, setQuery] = useState('')
  const actions = useScheduleActions({
    slug,
    client,
    onChanged,
    onStarted: () =>
      void queryClient.invalidateQueries({ queryKey: ['agent-panel-activity', slug] }),
  })
  if (schedules.length === 0) return null
  const sorted = sortSchedules(schedules)
  const shown = query
    ? sorted.filter((s) => matchesAllTerms([s.name, cadenceOf(s)], query))
    : sorted
  const only = sorted.length === 1 ? sorted[0] : undefined
  const paused = sorted.filter((s) => !s.enabled).length
  return (
    <PanelCard
      card="schedule"
      title="Schedule"
      summary={
        only
          ? `${cadenceOf(only)}${only.enabled ? '' : ' · Paused'}`
          : `${sorted.length} schedules${paused > 0 ? ` · ${paused} paused` : ''}`
      }
    >
      {sorted.length > QUICK_FILTER_THRESHOLD ? (
        <PanelFilter search={{ label: 'Find a schedule', value: query, onChange: setQuery }} />
      ) : null}
      {shown.length === 0 ? (
        <StateView
          state="nothing_found"
          size="inline"
          message="No schedule matches that search."
          action={
            <Button size="small" variant="secondary" onClick={() => setQuery('')}>
              Clear search
            </Button>
          }
        />
      ) : (
        <SchedulesList
          schedules={shown}
          canRun={(s) => manage && runsAvailable && actions.canRun(s)}
          runPending={actions.runPending}
          onRun={(s) => actions.runNow.mutate(s)}
          menuFor={(s) =>
            manage
              ? [
                  ...(editHref
                    ? [{ label: 'Edit…', href: `${editHref}&schedule=${encodeURIComponent(s.id)}` }]
                    : []),
                  ...actions.menu(s),
                ]
              : []
          }
        />
      )}
      {editHref ? <AppLink href={editHref}>Manage schedules</AppLink> : null}
      {actions.confirmRemove}
    </PanelCard>
  )
}
