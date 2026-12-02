import { AppLink, StatusMark, relativeAgo } from '../../patterns'
import { runStatus } from '../../patterns/statusWords'
import type { AgentSchedule } from '../agent-settings/schedules'
import { pluralize } from '../../patterns/pluralize'

const historyHref = (agentId: string, scheduleId: string) =>
  `/agents?open=${encodeURIComponent(agentId)}&schedule=${encodeURIComponent(scheduleId)}`

export function LastRun({ agentId, row, now }: { agentId: string; row: AgentSchedule; now: Date }) {
  const history = <AppLink href={historyHref(agentId, row.id)}>History →</AppLink>
  if (row.last_run) {
    const status = runStatus(row.last_run.status, null, row.last_run.end_reason)
    const needs = row.attention_count
    return (
      <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-1 tw:text-sm">
        <StatusMark {...status} />
        <span>{relativeAgo(row.last_run.started_at, now)}</span>
        {needs > 0 && (
          <>
            {' · '}
            <strong>{pluralize(needs, 'needs', 'need')} you</strong>
          </>
        )}
        {' · '}
        {history}
      </p>
    )
  }
  if (row.last_status)
    return <p className="tw:m-0 tw:text-sm">No outcome recorded yet · {history}</p>
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
      Hasn’t run yet — its first run is the next time on its cadence
    </p>
  )
}
