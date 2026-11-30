import { Button, ButtonInline } from '@keboola/design'
import { AppLink, OverflowMenu, Segmented, StatusMark } from '../../patterns'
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

export function RunStrip({
  mode,
  run,
  steps,
  runs,
  heldId,
  held,
  onPick,
  runHref,
  runsHref,
  textHref,
  designVersion,
  onShowVersion,
  cost,
}: {
  mode: RunMode
  run: WorkflowRun | undefined
  steps?: readonly Pick<RunStep, 'waits_for'>[]
  runs?: readonly WorkflowRun[]
  heldId: string
  held: boolean
  onPick: (mode: RunMode) => void
  runHref: (runId: string) => string
  runsHref: string
  textHref: string
  designVersion?: number
  onShowVersion?: (version: number) => void
  cost?: string | null
}) {
  const now = useNow()
  const when = run ? momentText(startOf(run), now, { withDay: true }) : ''
  const ranOn = run?.definition_version ?? null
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
  const sentence = mode === 'run' && run ? runSentence(run, steps) : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-3 tw:gap-y-2 tw:rounded-lg tw:bg-muted tw:p-1.5 tw:pr-3">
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
        {mode === 'run' && run && (
          <span className="tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:gap-x-2 tw:text-sm">
            <StatusMark size="md" {...runMark(run)} />
            {sentence && <span className="tw:font-semibold">{sentence}</span>}
            <span className="tw:text-muted-foreground">
              {[
                modeLabel(run),
                ranOn != null ? `version ${ranOn}` : null,
                runElapsed(run, now),
                cost ?? null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </span>
        )}
        {mode === 'design' && (
          <span className="tw:text-sm tw:text-muted-foreground">
            {designVersion != null
              ? `Version ${designVersion} · click a step to change it`
              : 'Click a step to change it'}
          </span>
        )}
        <span className="tw:ml-auto tw:flex tw:flex-wrap tw:items-center tw:gap-3">
          {!held && (
            <OverflowMenu
              label="Show another run"
              items={menu}
              align="end"
              trigger={
                <Button type="button" variant="invisible" size="small">
                  {mode === 'run' ? 'Change run' : 'Show a run'}
                </Button>
              }
            />
          )}
          {mode === 'run' && <AppLink href={textHref}>Read the run as text</AppLink>}
        </span>
      </div>
      {mode === 'run' && ranOn != null && designVersion != null && ranOn !== designVersion && (
        <span className="tw:px-1.5 tw:text-xs tw:text-muted-foreground">
          {`This run used version ${ranOn}, so the diagram is version ${ranOn}. Design shows version ${designVersion}. `}
          {onShowVersion && (
            <ButtonInline onClick={() => onShowVersion(ranOn)}>
              {`Show version ${ranOn} in Design`}
            </ButtonInline>
          )}
        </span>
      )}
      {held && <HeldHint id={heldId}>Save or cancel your changes to show a run.</HeldHint>}
    </div>
  )
}
