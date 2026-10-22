import { Fragment } from 'react'
import { checkText, type CheckState } from './check-state'
import type { Verification } from './types'
import { WorseCheckName } from './WorseCheckName'

const marginPoints = (margin: number): number => Math.round(margin * 100)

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
