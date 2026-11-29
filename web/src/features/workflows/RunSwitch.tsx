import { AppLink, Segmented, StatusMark } from '../../patterns'
import { relativeAgo } from '../../patterns/moment'
import { HeldHint } from './HeldHint'
import { runMark } from './runs'
import type { WorkflowRun } from './types'
import { useNow } from './useNow'

export type RunMode = 'design' | 'run'

export function RunSwitch({
  mode,
  run,
  textHref,
  heldId,
  held,
  onPick,
}: {
  mode: RunMode
  run: WorkflowRun | undefined
  textHref: string
  heldId: string
  held: boolean
  onPick: (mode: RunMode) => void
}) {
  const now = useNow()
  const when = run ? relativeAgo(run.started_at ?? run.created_at, now) : ''
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-3 tw:rounded-lg tw:bg-muted tw:p-1.5 tw:pr-3">
        <Segmented
          type="single"
          size="small"
          aria-label="Show the design or a run"
          aria-describedby={held ? heldId : undefined}
          value={mode}
          disabled={held}
          onValueChange={(next: string) => next && onPick(next as RunMode)}
        >
          <Segmented.Item value="design">Design</Segmented.Item>
          <Segmented.Item value="run">{when ? `Run · ${when}` : 'Run'}</Segmented.Item>
        </Segmented>
        {mode === 'run' && run && <StatusMark size="md" {...runMark(run)} />}
        {mode === 'design' && (
          <span className="tw:text-sm tw:text-muted-foreground">Click a step to change it</span>
        )}
        {mode === 'run' && (
          <span className="tw:ml-auto">
            <AppLink href={textHref}>Read the run as text</AppLink>
          </span>
        )}
      </div>
      {held && <HeldHint id={heldId}>Save or cancel your changes to show a run.</HeldHint>}
    </div>
  )
}
