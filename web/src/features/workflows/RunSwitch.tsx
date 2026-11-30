import { Button, ButtonInline } from '@keboola/design'
import { AppLink, OverflowMenu, Segmented, StatusMark } from '../../patterns'
import { momentText, relativeAgo } from '../../patterns/moment'
import type { OverflowMenuItem } from '../../patterns/OverflowMenu'
import { HeldHint } from './HeldHint'
import { modeLabel, runMark } from './runs'
import type { WorkflowRun } from './types'
import { useNow } from './useNow'

export type RunMode = 'design' | 'run'

const MENU_RUNS = 10

const startOf = (run: WorkflowRun): string => run.started_at ?? run.created_at

export function runName(run: WorkflowRun, now: Date): string {
  return `${modeLabel(run)} · ${momentText(startOf(run), now, { withDay: true })}`
}

export function RunSwitch({
  mode,
  run,
  textHref,
  heldId,
  held,
  onPick,
  runs,
  runHref,
  runsHref,
  designVersion,
  onShowVersion,
}: {
  mode: RunMode
  run: WorkflowRun | undefined
  textHref: string
  heldId: string
  held: boolean
  onPick: (mode: RunMode) => void
  runs?: readonly WorkflowRun[]
  runHref?: (runId: string) => string
  runsHref?: string
  designVersion?: number
  onShowVersion?: (version: number) => void
}) {
  const now = useNow()
  const when = run ? relativeAgo(startOf(run), now) : ''
  const ranOn = run?.definition_version ?? null
  const others: OverflowMenuItem[] =
    runs && runHref
      ? [...runs]
          .sort((a, b) => (startOf(a) < startOf(b) ? 1 : -1))
          .slice(0, MENU_RUNS)
          .map((item) => ({
            label: [
              runName(item, now),
              runMark(item).label,
              item.definition_version != null ? `version ${item.definition_version}` : null,
              item.id === run?.id ? 'shown now' : null,
            ]
              .filter(Boolean)
              .join(' · '),
            href: runHref(item.id),
          }))
      : []
  const menu: OverflowMenuItem[] = runsHref
    ? [...others, { label: 'All runs', href: runsHref, separator: others.length > 0 }]
    : others
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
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
          <Segmented.Item value="run">
            {mode === 'design' && when ? `Run · ${when}` : 'Run'}
          </Segmented.Item>
        </Segmented>
        {mode === 'run' && run && (
          <span className="tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:gap-x-2 tw:text-sm">
            <span className="tw:font-semibold">{modeLabel(run)}</span>
            <span className="tw:text-muted-foreground">
              {[
                momentText(startOf(run), now, { withDay: true }),
                ranOn != null ? `version ${ranOn}` : null,
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
            <StatusMark size="md" {...runMark(run)} />
          </span>
        )}
        {mode === 'run' && menu.length > 1 && (
          <OverflowMenu
            label="Show another run"
            items={menu}
            align="start"
            trigger={
              <Button type="button" variant="secondary" size="small">
                Change run
              </Button>
            }
          />
        )}
        {mode === 'design' && (
          <span className="tw:text-sm tw:text-muted-foreground">
            {designVersion != null
              ? `Version ${designVersion} · click a step to change it`
              : 'Click a step to change it'}
          </span>
        )}
        {mode === 'run' && (
          <span className="tw:ml-auto tw:flex tw:items-center tw:gap-4">
            {runsHref && <AppLink href={runsHref}>All runs</AppLink>}
            <AppLink href={textHref}>Read the run as text</AppLink>
          </span>
        )}
      </div>
      {mode === 'run' && ranOn != null && designVersion != null && ranOn !== designVersion && (
        <span className="tw:px-1.5 tw:text-xs tw:text-muted-foreground">
          {`This run used version ${ranOn}, so the diagram below is version ${ranOn}. Design shows version ${designVersion}. `}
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
