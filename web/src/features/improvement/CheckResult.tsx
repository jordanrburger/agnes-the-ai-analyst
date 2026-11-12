import { Fragment } from 'react'
import { checkText, type CheckState } from './check-state'
import type { Verification, WorseCheck } from './types'
import { WorseCheckName } from './WorseCheckName'

const marginPoints = (margin: number): number => Math.round(margin * 100)

const counts = (check: WorseCheck): string =>
  `${check.baseline_passes} of ${check.baseline_attempts} right without it, ${check.candidate_passes} of ${check.candidate_attempts} with it`

const bar = (check: WorseCheck, neighbourMargin: number): string =>
  check.role === 'regression'
    ? `a drop of ${marginPoints(neighbourMargin)} percentage points fails`
    : 'any drop fails'

export const CheckResult = ({
  state,
  verification,
}: {
  state: CheckState
  verification: Verification
}) => {
  if (state.kind === 'no_gain')
    return (
      <>{`${state.label}: not enough gain to pass (needs a gain of ${marginPoints(verification.margin)} percentage points)`}</>
    )
  const worse = verification.worse_checks
  if (state.kind !== 'failed' || worse.length === 0) return <>{checkText(state)}</>
  const neighbourMargin = verification.neighbour_margin
  if (neighbourMargin != null)
    return (
      <>
        {state.label}:{' '}
        {worse.map((check, index) => (
          <Fragment key={check.check_id}>
            {index > 0 && '; '}
            <WorseCheckName check={check} /> got worse ({counts(check)};{' '}
            {bar(check, neighbourMargin)})
          </Fragment>
        ))}
      </>
    )
  return (
    <>
      {state.label}:{' '}
      {worse.map((check, index) => (
        <Fragment key={check.check_id}>
          {index > 0 && ', '}
          <WorseCheckName check={check} />
        </Fragment>
      ))}{' '}
      got worse (any drop fails)
    </>
  )
}
