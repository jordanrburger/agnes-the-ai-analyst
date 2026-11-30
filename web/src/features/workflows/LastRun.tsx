import { AppLink, StatusMark } from '../../patterns'
import { momentText } from '../../patterns/moment'
import { modeLabel, runMark } from './runs'
import type { WorkflowRun } from './types'
import { useNow } from './useNow'

export function LastRun({ run, href }: { run: WorkflowRun; href: string }) {
  const now = useNow()
  return (
    <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-x-2 tw:rounded-lg tw:bg-muted tw:px-3 tw:py-2 tw:text-sm">
      <span className="tw:text-muted-foreground">Last run</span>
      <span className="tw:font-semibold">{modeLabel(run)}</span>
      <span className="tw:text-muted-foreground">
        {momentText(run.started_at ?? run.created_at, now, { withDay: true })}
      </span>
      <StatusMark {...runMark(run)} />
      <span className="tw:ml-auto">
        <AppLink href={href}>Open this run</AppLink>
      </span>
    </p>
  )
}
