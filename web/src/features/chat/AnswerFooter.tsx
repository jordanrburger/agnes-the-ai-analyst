import { AnswerActions, type AnswerVote } from '@keboola/design'
import { FilePlus, Pin, Zap } from '@keboola/design/icons'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import { apiErrorCode } from '../../api/errorMessages'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<boolean>

export interface AnswerPin {
  candidate: PinCandidate
  pin: PinToHome
}

export const AnswerFooter = ({
  copyText,
  question,
  turnId,
  onFeedback,
  onAskAgain,
  pinToHome,
}: {
  copyText: string
  question: string
  turnId: string | undefined
  onFeedback: SendFeedback
  onAskAgain: (() => void) | undefined
  pinToHome: AnswerPin | undefined
}) => {
  const [vote, setVote] = useState<AnswerVote | null>(null)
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
  const rate = (next: AnswerVote) => {
    if (!turnId) {
      toast.warning("Couldn't send feedback.")
      return
    }
    void onFeedback(turnId, next).then((ok) => {
      if (ok) setVote(next)
    })
  }
  return (
    <AnswerActions
      copyText={copyText}
      extraActions={
        copyText
          ? [
              ...(pinToHome
                ? [
                    {
                      id: 'pin-home',
                      label: pinned ? PIN_COPY.pinned : PIN_COPY.label,
                      icon: <Pin />,
                      onSelect: () => pinNow(pinToHome),
                    },
                  ]
                : []),
              {
                id: 'artifact',
                label: 'Save as artifact',
                icon: <FilePlus />,
                onSelect: () => {
                  if (!handAnswerToArtifact(copyText, question)) {
                    toast.warning("Couldn't hand the answer to the new artifact form.")
                  }
                },
              },
              {
                id: 'agent',
                label: 'Make it an agent',
                icon: <Zap />,
                onSelect: () => {
                  if (!handQuestionToAgentBuilder(question)) {
                    toast.warning("Couldn't hand the question to the agent builder.")
                  }
                },
              },
            ]
          : undefined
      }
      onCopy={() => toast.success('Message copied')}
      vote={vote}
      onVote={rate}
      labels={{ up: 'Good answer', down: 'Bad answer' }}
      onDownComment={(text) => {
        if (turnId && text.trim()) void onFeedback(turnId, 'down', text.trim())
      }}
      commentPlaceholder="What was wrong? (optional)"
      onRegenerate={onAskAgain}
      regenerateLabel="Ask the same question again"
    />
  )
}
