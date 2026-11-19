import { useState } from 'react'
import { apiErrorCode } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'

export interface AnswerPin {
  candidate: PinCandidate
  pin: PinToHome
}

export const usePinAnswer = () => {
  const [pinned, setPinned] = useState(false)
  const [pinning, setPinning] = useState(false)
  const pinNow = (target: AnswerPin) => {
    if (pinned || pinning) return
    setPinning(true)
    target.pin(target.candidate).then(
      ({ reused }) => {
        setPinned(true)
        setPinning(false)
        toast.success(reused ? PIN_COPY.already : PIN_COPY.toast, {
          timeout: 6000,
          action: { label: PIN_COPY.open, onClick: () => window.location.assign('/dashboard') },
        })
      },
      (error: unknown) => {
        setPinning(false)
        toast.warning(pinFailureCopy(apiErrorCode(error) ?? ''))
      },
    )
  }
  return { pinned, pinning, pinNow }
}
