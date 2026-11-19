import { AnswerActions, Button, type AnswerVote } from '@keboola/design'
import { Copy, Ellipsis, FilePlus, Info, Pin, Zap } from '@keboola/design/icons'
import { useState } from 'react'
import {
  ChatAnswerActions,
  formatExact,
  OverflowMenu,
  Timestamp,
  useLookNext,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { copyText as copyToClipboard } from '../../patterns/useCopy'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'
import type { BadAnswer, SendBadAnswer } from './badAnswer'
import { QuickFeedbackCard } from './QuickFeedbackCard'
import { PIN_COPY } from './pinHome'
import { plainAnswerText } from './plainCopy'
import { usePinAnswer, type AnswerPin } from './usePinAnswer'

const MENU_ORDER = ['artifact', 'pin-home', 'agent', 'run-details']

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<void>

export type { AnswerPin } from './usePinAnswer'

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
  const { pinned, pinNow } = usePinAnswer()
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
  const extras = [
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
  ]
  const plain = plainAnswerText(copyText)
  const copyAction = plain
    ? [
        {
          id: 'copy',
          label: 'Copy answer',
          icon: <Copy />,
          onSelect: () => void copyToClipboard(plain, { copied: 'Message copied' }),
        },
      ]
    : []
  const actions = (
    <ChatAnswerActions time={!next && createdAt ? <Timestamp value={createdAt} /> : undefined}>
      <AnswerActions
        groupDivider={next || undefined}
        timestamp={next && createdAt ? formatExact(createdAt) : undefined}
        voteStyle={next ? 'quiet' : undefined}
        extraActions={next ? copyAction : [...copyAction, ...extras]}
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
      {next && extras.length > 0 && (
        <OverflowMenu
          label="More actions"
          tooltip="More"
          items={[...extras]
            .sort((a, b) => MENU_ORDER.indexOf(a.id) - MENU_ORDER.indexOf(b.id))
            .map((item) => ({ label: item.label, onSelect: item.onSelect }))}
          trigger={
            <Button variant="invisible" size="icon-xs" aria-label="More actions">
              <Ellipsis aria-hidden />
            </Button>
          }
        />
      )}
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
