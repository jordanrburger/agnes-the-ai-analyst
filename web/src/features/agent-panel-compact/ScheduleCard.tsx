import { AppLink } from '../../patterns'
import { StatusMark } from '../../patterns/StatusMark'
import { cadenceWords } from '../agent-schedules/cadence'
import type { ScheduleRow } from '../agent-schedules/types'
import { sortSchedules } from '../agents-list/agentParts'
import { PanelCard } from './PanelCard'

export function ScheduleCard({
  schedules,
  manageHref,
}: {
  schedules: ScheduleRow[]
  manageHref?: string
}) {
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
      <ul className="agent-panel-compact__list">
        {sorted.map((s) => (
          <li key={s.id} title={s.name} className="agent-panel-compact__row">
            {cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone)}
            {s.enabled ? null : <StatusMark tone="paused" />}
          </li>
        ))}
      </ul>
      {manageHref ? <AppLink href={manageHref}>Manage schedules</AppLink> : null}
    </PanelCard>
  )
}
