import { Button, ButtonInline } from '@keboola/design'
import { OverflowMenu, Segmented, StatusMark } from '../../patterns'
import { momentText } from '../../patterns/moment'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { HeldHint } from './HeldHint'
import { isOpen, modeLabel, runElapsed, runMark, runNote } from './runs'
import type { RunStep, WorkflowRun } from './types'
import { useNow } from './useNow'

export type RunMode = 'design' | 'run'

export const RUN_STEPS_ANCHOR = 'workflow-run-steps'

const MENU_RUNS = 10

const startOf = (run: WorkflowRun): string => run.started_at ?? run.created_at

export function runName(run: WorkflowRun, now: Date): string {
  return `${modeLabel(run)} · ${momentText(startOf(run), now, { withDay: true })}`
}

export function runSentence(
  run: WorkflowRun,
  steps: readonly Pick<RunStep, 'waits_for'>[] | undefined,
): string | null {
  if (!isOpen(run)) return null
  const wait = [...(steps ?? [])].reverse().find((step) => step.waits_for)?.waits_for
  if (wait?.you) return 'Waiting for you'
  if (wait?.name) return `Waiting for ${wait.name}`
  return runNote(run)
}

export function RunSwitch({
  mode,
  run,
  runs,
  heldId,
  held,
  onPick,
  runHref,
  runsHref,
}: {
  mode: RunMode
  run: WorkflowRun | undefined
  runs?: readonly WorkflowRun[]
  heldId: string
  held: boolean
  onPick: (mode: RunMode) => void
  runHref: (runId: string) => string
  runsHref: string
}) {
  const now = useNow()
  const when = run ? momentText(startOf(run), now, { withDay: true }) : ''
  const others: OverflowMenuItem[] = [...(runs ?? [])]
    .sort((a, b) => (startOf(a) < startOf(b) ? 1 : -1))
    .slice(0, MENU_RUNS)
    .map((item) => ({
      label: [
        runName(item, now),
        runMark(item).label,
        item.definition_version != null ? `version ${item.definition_version}` : null,
        item.id === run?.id && mode === 'run' ? 'shown now' : null,
      ]
        .filter(Boolean)
        .join(' · '),
      href: runHref(item.id),
    }))
  const menu: OverflowMenuItem[] = [
    ...others,
    { label: 'All runs', href: runsHref, separator: others.length > 0 },
  ]
  return (
    <>
      {held && <HeldHint id={heldId}>Save or cancel your changes to show a run.</HeldHint>}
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
      {!held && (
        <OverflowMenu
          label="Show another run"
          items={menu}
          align="end"
          trigger={
            <Button type="button" variant="invisible" size="small">
              Change run
            </Button>
          }
        />
      )}
    </>
  )
}

export function RunStatus({
  run,
  steps,
  cost,
  designVersion,
  onShowVersion,
  onReadAsText,
}: {
  run: WorkflowRun
  steps?: readonly Pick<RunStep, 'waits_for'>[]
  cost?: string | null
  designVersion?: number
  onShowVersion?: (version: number) => void
  onReadAsText: () => void
}) {
  const now = useNow()
  const sentence = runSentence(run, steps)
  const waiting = sentence?.startsWith('Waiting for') === true
  const mark = runMark(run)
  const ranOn = run.definition_version ?? null
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-1 tw:text-sm">
        <StatusMark
          size="md"
          tone={waiting ? 'needs-you' : mark.tone}
          label={waiting && sentence ? sentence : mark.label}
        />
        {!waiting && sentence && <span>{sentence}</span>}
        <span className="tw:text-muted-foreground">
          {[
            modeLabel(run),
            momentText(startOf(run), now, { withDay: true }),
            ranOn != null ? `version ${ranOn}` : null,
            runElapsed(run, now),
            cost ?? null,
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
        <span className="tw:ml-auto">
          <ButtonInline onClick={onReadAsText}>Read the run as text</ButtonInline>
        </span>
      </div>
      {ranOn != null && designVersion != null && ranOn !== designVersion && (
        <span className="tw:text-xs tw:text-muted-foreground">
          {`This run used version ${ranOn}, so the diagram is version ${ranOn}. Design shows version ${designVersion}. `}
          {onShowVersion && (
            <ButtonInline onClick={() => onShowVersion(ranOn)}>
              {`Show version ${ranOn} in Design`}
            </ButtonInline>
          )}
        </span>
      )}
    </div>
  )
}
