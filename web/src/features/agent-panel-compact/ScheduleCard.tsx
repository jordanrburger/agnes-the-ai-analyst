import { ButtonInline } from '@keboola/design'
import { cadenceWords } from '../agent-schedules/cadence'
import type { ScheduleRow } from '../agent-schedules/types'
import { sortSchedules } from '../agents-list/agentParts'
import { PanelCard } from './PanelCard'

export function ScheduleCard({
  schedules,
  onManage,
}: {
  schedules: ScheduleRow[]
  onManage?: () => void
}) {
  if (schedules.length === 0) return null
  return (
    <PanelCard card="schedule" title="Schedule">
      <ul className="agent-panel-compact__list">
        {sortSchedules(schedules).map((s) => (
          <li key={s.id} title={s.name}>
            {cadenceWords(s.schedule_label, s.schedule, s.next_run_at, s.timezone)}
            {s.enabled ? null : <span className="agent-panel-about__state"> · paused</span>}
          </li>
        ))}
      </ul>
      {onManage ? (
        <ButtonInline variant="link-reverse" onClick={onManage}>
          Manage schedules
        </ButtonInline>
      ) : null}
    </PanelCard>
  )
}
