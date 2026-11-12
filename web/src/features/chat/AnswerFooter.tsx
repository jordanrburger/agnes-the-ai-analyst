import { AnswerActions, type AnswerVote } from '@keboola/design'
import { FilePlus, Info, Pin, Zap } from '@keboola/design/icons'
import { useState } from 'react'
import { ChatAnswerActions, formatExact, Timestamp, useLookNext } from '../../patterns'
import { toast } from '../../patterns/toast'
import { apiErrorCode } from '../../api/errorMessages'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'
import type { BadAnswer, SendBadAnswer } from './badAnswer'
import { QuickFeedbackCard } from './QuickFeedbackCard'
import { PIN_COPY, pinFailureCopy, type PinCandidate, type PinToHome } from './pinHome'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<void>

export interface AnswerPin {
  candidate: PinCandidate
  pin: PinToHome
}

export const AnswerFooter = ({
  createdAt,
  copyText,
  question,
  canMakeAgent = true,
  turnId,
  onFeedback,
  onAskAgain,
  pinToHome,
  onRunDetails,
  onBadAnswer,
  canFix = false,
  focusComposer,
}: {
  createdAt?: string
  copyText: string
  question: string
  canMakeAgent?: boolean
  turnId: string | undefined
  onFeedback: SendFeedback
  onAskAgain: (() => void) | undefined
  pinToHome: AnswerPin | undefined
  onRunDetails?: () => void
  onBadAnswer?: SendBadAnswer
  canFix?: boolean
  focusComposer?: () => void
}) => {
  const next = useLookNext()
  const [vote, setVote] = useState<AnswerVote | null>(null)
  const [askingWhy, setAskingWhy] = useState(false)
  const [sendingWhy, setSendingWhy] = useState(false)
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
    onFeedback(turnId, next).then(
      () => {
        setVote(next)
        setAskingWhy(next === 'down' && onBadAnswer !== undefined)
      },
      () => undefined,
    )
  }
  const sendWhy = (detail: BadAnswer) => {
    if (!turnId || !onBadAnswer) return
    setSendingWhy(true)
    onBadAnswer(turnId, question, detail).then(
      () => {
        setSendingWhy(false)
        setAskingWhy(false)
        focusComposer?.()
      },
      () => setSendingWhy(false),
    )
  }
  const actions = (
    <ChatAnswerActions time={!next && createdAt ? <Timestamp value={createdAt} /> : undefined}>
      <AnswerActions
        copyText={copyText}
        groupDivider={next || undefined}
        timestamp={next && createdAt ? formatExact(createdAt) : undefined}
        voteStyle={next ? 'quiet' : undefined}
        extraActions={[
          ...(onRunDetails
            ? [{ id: 'run-details', label: 'Run details', icon: <Info />, onSelect: onRunDetails }]
            : []),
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
          ...(copyText
            ? [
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
              ]
            : []),
          ...(copyText && canMakeAgent
            ? [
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
            : []),
        ]}
        onCopy={() => toast.success('Message copied')}
        onCopyError={() => toast.warning("Couldn't copy to clipboard")}
        vote={vote}
        onVote={rate}
        labels={{ up: 'Good answer', down: 'Bad answer' }}
        onDownComment={
          onBadAnswer
            ? undefined
            : (text) =>
                turnId && text.trim() ? onFeedback(turnId, 'down', text.trim()) : undefined
        }
        commentPlaceholder="What was wrong? (optional)"
        onRegenerate={onAskAgain}
        regenerateLabel="Ask the same question again"
      />
    </ChatAnswerActions>
  )
  if (!askingWhy) return actions
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {actions}
      <QuickFeedbackCard
        sending={sendingWhy}
        canFix={canFix}
        onSend={sendWhy}
        onClose={() => {
          setAskingWhy(false)
          focusComposer?.()
        }}
      />
    </div>
  )
}
