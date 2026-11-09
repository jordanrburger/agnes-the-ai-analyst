import { InlineStepLabel } from '@keboola/design'
import { stepKind, StepKindIcon, useLookNext } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { STEP_APPROVAL } from './approvalView'
import type { ToolPart } from './model'
import { hasStepDetail, StepDetail } from './StepDetail'
import { stepLabels } from './stepLabels'
import { refusedLine, stepMeta, stepVariant } from './steps'
import { errorLine } from './toolText'

export const StepRow = ({ part, live, now }: { part: ToolPart; live: boolean; now: number }) => {
  const labels = stepLabels(part.tool, part.args)
  const variant = stepVariant(part, live)
  const failure = variant === 'error' ? errorLine(part.result) : ''
  const refused = refusedLine(part)
  const approval = part.approval && !refused ? STEP_APPROVAL[part.approval] : ''
  const meta = [stepMeta(part, live, now), approval, failure].filter(Boolean).join(' · ')
  const label = refused ?? (variant === 'processing' ? labels.present : labels.past)
  const next = useLookNext()
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  const icon =
    next && variant !== 'processing' && !part.stopped ? (
      <StepKindIcon kind={stepKind(part.tool, command)} />
    ) : undefined
  return (
    <InlineStepLabel
      variant={variant}
      icon={icon}
      meta={meta || undefined}
      detail={hasStepDetail(part) ? <StepDetail part={part} /> : undefined}
    >
      {labels.href ? (
        <AppLink href={labels.href} title="Open your organization's definitions">
          {label}
        </AppLink>
      ) : (
        label
      )}
    </InlineStepLabel>
  )
}
