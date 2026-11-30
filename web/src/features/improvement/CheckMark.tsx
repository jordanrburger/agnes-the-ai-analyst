import { InfoTip, StatusMark, type StatusTone } from '../../patterns'
import { autopilotOn } from './autopilot'
import { checkState, type CheckKind, type CheckSubject } from './check-state'

const CHECK_TONES: Record<Exclude<CheckKind, 'not_checked'>, StatusTone> = {
  queued: 'running',
  checking: 'running',
  verified: 'ready',
  no_gain: 'stopped',
  failed: 'failed',
  could_not_check: 'stopped',
  decided_without: 'stopped',
}

export const CheckMark = ({
  proposal,
  withReason = false,
}: {
  proposal: CheckSubject
  withReason?: boolean
}) => {
  const state = checkState(proposal)
  if (autopilotOn() || state.kind === 'not_checked') return null
  return (
    <span className="tw:inline-flex tw:flex-col tw:gap-1">
      <span className="tw:inline-flex tw:items-center tw:gap-1">
        <StatusMark tone={CHECK_TONES[state.kind]} label={state.label} />
        {state.detail && <InfoTip label={`${state.label} check details`}>{state.detail}</InfoTip>}
      </span>
      {withReason && state.reason && (
        <span className="tw:text-xs tw:text-muted-foreground">{state.reason}</span>
      )}
    </span>
  )
}
