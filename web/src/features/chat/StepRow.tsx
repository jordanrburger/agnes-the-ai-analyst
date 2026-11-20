import { InlineStepLabel } from '@keboola/design'
import { stepKind, StepKindIcon, useLookNext } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { STEP_APPROVAL } from './approvalView'
import type { ToolPart } from './model'
import { hasStepDetail, StepDetail } from './StepDetail'
import { partLabels, refusedLine, repeatMeta, stepMeta, stepVariant, WAITING_FOR_OK } from './steps'
import { errorLine, notConnectedTarget } from './toolText'

export const StepRow = ({
  part,
  repeats = [part],
  live,
  now,
}: {
  part: ToolPart
  repeats?: readonly ToolPart[]
  live: boolean
  now: number
}) => {
  const labels = partLabels(part)
  const variant = stepVariant(part, live)
  const failure =
    variant !== 'error'
      ? ''
      : notConnectedTarget(part.result)
        ? 'Not connected'
        : errorLine(part.result)
  const refused = refusedLine(part)
  const waiting = variant === 'processing' && part.approval === 'waiting'
  const approval = part.approval && !refused && !waiting ? STEP_APPROVAL[part.approval] : ''
  const timing = repeats.length > 1 ? '' : stepMeta(part, live, now)
  const meta = waiting
    ? ''
    : [timing, approval, failure, repeatMeta(repeats.length)].filter(Boolean).join(' · ')
  const label =
    refused ?? (waiting ? WAITING_FOR_OK : variant === 'processing' ? labels.present : labels.past)
  const next = useLookNext()
  const command = typeof part.args.command === 'string' ? part.args.command : ''
  const icon =
    next && variant !== 'processing' && !part.stopped ? (
      <StepKindIcon kind={stepKind(part.tool, command)} problem={variant === 'error'} />
    ) : undefined
  const detailed = repeats.filter(hasStepDetail)
  return (
    <div className="chat-step-row" data-failed={variant === 'error' || undefined}>
      <InlineStepLabel
        variant={variant}
        icon={icon}
        meta={meta || undefined}
        detail={
          detailed.length === 1 && detailed[0] ? (
            <StepDetail part={detailed[0]} />
          ) : detailed.length > 1 ? (
            <div className="tw:flex tw:flex-col tw:gap-2">
              {detailed.map((repeat) => (
                <StepDetail key={repeat.tool_use_id} part={repeat} />
              ))}
            </div>
          ) : undefined
        }
      >
        {labels.href ? (
          <AppLink href={labels.href} title="Open your organization's definitions">
            {label}
          </AppLink>
        ) : (
          label
        )}
      </InlineStepLabel>
    </div>
  )
}
