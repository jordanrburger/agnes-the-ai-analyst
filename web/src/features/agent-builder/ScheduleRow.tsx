import { RowActions, StatusMark } from '../../patterns'
import { BuilderItem } from '../../patterns/BuilderShell'
import { zoneWords } from '../../patterns/cadence'
import { scheduleCadenceText } from '../agent-settings/cadence'
import { LastRun } from './LastRun'
import { dispatchBadge, type AgentSchedule } from '../agent-settings/schedules'
import type { BuilderSchedules } from '../agent-settings/useBuilderSchedules'

export function ScheduleRow({
  agentId,
  row,
  now,
  zone,
  state,
}: {
  agentId: string
  row: AgentSchedule
  now: Date
  zone: string
  state: BuilderSchedules
}) {
  const cadence = scheduleCadenceText(row, now)
  const tip = `${row.schedule}${
    cadence
      ? row.timezone
        ? ` · times in ${row.timezone}`
        : ` · times in your time zone ${zoneWords(zone)}`
      : ''
  }`
  const badge = row.last_run && row.last_status !== 'owner_deactivated' ? null : dispatchBadge(row)
  const editing = state.draft.editing === row.id
  const running = state.running.includes(row.id)
  return (
    <BuilderItem
      title={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <span className={row.enabled ? undefined : 'tw:text-muted-foreground'}>{row.name}</span>
          <span className="tw:text-sm tw:font-normal tw:text-muted-foreground" title={tip}>
            {cadence ? `${row.enabled ? '' : 'Paused · '}${cadence}` : row.enabled ? '' : 'Paused'}
          </span>
          {!cadence && <code className="tw:text-sm tw:font-normal">{row.schedule}</code>}
          {badge && (
            <span title={badge.title}>
              <StatusMark tone={badge.tone} label={badge.label} />
            </span>
          )}
        </span>
      }
      actions={
        <RowActions
          actions={[
            ...(state.runsAvailable
              ? [
                  {
                    label: running ? 'Running…' : 'Run now',
                    disabled: running,
                    title: 'Run it once now, to test it. The next scheduled run is not moved.',
                    onClick: () => state.runNow(row),
                  },
                ]
              : []),
            {
              label: 'Edit',
              tone: editing ? ('primary' as const) : undefined,
              ariaLabel: editing ? `Editing ${row.name}` : `Edit ${row.name}`,
              onClick: () => state.startEdit(row),
            },
            {
              label: row.enabled ? 'Pause' : 'Resume',
              disabled: state.switching.includes(row.id),
              onClick: () => state.toggle(row),
            },
            { label: 'Delete', tone: 'danger' as const, onClick: () => state.askDelete(row) },
          ]}
        />
      }
    >
      <p className="tw:m-0 tw:truncate tw:text-sm tw:text-muted-foreground" title={row.prompt}>
        {row.prompt}
      </p>
      <LastRun agentId={agentId} row={row} now={now} />
    </BuilderItem>
  )
}
