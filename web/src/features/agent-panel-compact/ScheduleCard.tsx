import { AppLink } from '../../patterns'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import { cadenceWords } from '../agent-schedules/cadence'
import type { ScheduleRow } from '../agent-schedules/types'
import { useScheduleActions } from '../agent-schedules/useScheduleActions'
import { SchedulesList } from '../agent-conversation/SchedulesList'
import { sortSchedules } from '../agents-list/agentParts'
import { PanelCard } from './PanelCard'

export function ScheduleCard({
  slug,
  schedules,
  client,
  onChanged,
  manage,
  editHref,
}: {
  slug: string
  schedules: ScheduleRow[]
  client: AgentSchedulesApi
  onChanged: () => void
  manage: boolean
  editHref?: string
}) {
  const actions = useScheduleActions({ slug, client, onChanged })
  if (schedules.length === 0) return null
  const sorted = sortSchedules(schedules)
  const only = sorted.length === 1 ? sorted[0] : undefined
  const paused = sorted.filter((s) => !s.enabled).length
  return (
    <PanelCard
      card="schedule"
      title="Schedule"
      summary={
        only
          ? `${cadenceWords(only.schedule_label, only.schedule, only.next_run_at, only.timezone)}${only.enabled ? '' : ' · Paused'}`
          : `${sorted.length} schedules${paused > 0 ? ` · ${paused} paused` : ''}`
      }
    >
      <SchedulesList
        schedules={sorted}
        canRun={(s) => manage && actions.canRun(s)}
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
      {editHref ? <AppLink href={editHref}>Manage schedules</AppLink> : null}
      {actions.confirmRemove}
    </PanelCard>
  )
}
