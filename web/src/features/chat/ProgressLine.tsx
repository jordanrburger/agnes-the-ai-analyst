import { InlineStepLabel } from '@keboola/design'
import type { ToolPart } from './model'
import { StepNotes } from './StepNotes'
import { progressLine, runVariant } from './steps'
import { notConnectedTarget, errorLine } from './toolText'
import { useNow } from './useNow'

export const ProgressLine = ({
  parts,
  live,
  recovered,
}: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
}) => {
  const running = live && parts.some((p) => p.state === 'input-available')
  const now = useNow(running)
  const label = progressLine(parts, live, now, recovered)
  const reasons =
    live || recovered
      ? []
      : [
          ...new Set(
            parts
              .filter((p) => p.state === 'output-error' && notConnectedTarget(p.result) === null)
              .map((p) => errorLine(p.result))
              .filter(Boolean),
          ),
        ]
  return (
    <div
      className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1"
      role={running ? 'status' : undefined}
      aria-live={running ? 'polite' : undefined}
    >
      <InlineStepLabel variant={runVariant(parts, live, recovered)}>{label}</InlineStepLabel>
      {reasons.map((reason) => (
        <p key={reason} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {reason}
        </p>
      ))}
      <StepNotes parts={parts} live={live} recovered={recovered} running={running} />
    </div>
  )
}
