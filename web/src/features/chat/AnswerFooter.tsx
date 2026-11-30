import { AnswerActions, Button, type AnswerVote } from '@keboola/design'
import {
  Copy,
  Ellipsis,
  FilePlus,
  Info,
  MessageSquarePlus,
  Pin,
  RotateCcw,
  Zap,
} from '@keboola/design/icons'
import { useState } from 'react'
import { ChatAnswerActions, OverflowMenu, Timestamp, useLookNext } from '../../patterns'
import { IconButton } from '../../patterns/IconButton'
import { toast } from '../../patterns/toast'
import { copyText as copyToClipboard } from '../../patterns/useCopy'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'
import { useBubbleActions } from './bubbleActions'
import type { BadAnswer, SendBadAnswer } from './badAnswer'
import { QuickFeedbackCard } from './QuickFeedbackCard'
import { PIN_COPY } from './pinHome'
import { plainAnswerText } from './plainCopy'
import { usePinAnswer, type AnswerPin } from './usePinAnswer'

const MENU_ORDER = ['continue', 'artifact', 'pin-home', 'agent', 'run-details']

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
  onContinueTopic,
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
  onContinueTopic?: () => void
}) => {
  const next = useLookNext()
  const bubbles = useBubbleActions()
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
  const reactedDown = bubbles !== null && turnId !== undefined && bubbles.downTurn === turnId
  const stopAsking = () => {
    setAskingWhy(false)
    if (reactedDown) bubbles.clearDown()
  }
  const sendWhy = (detail: BadAnswer) => {
    if (!turnId || !onBadAnswer) return
    setSendingWhy(true)
    onBadAnswer(turnId, question, detail).then(
      () => {
        setSendingWhy(false)
        stopAsking()
        focusComposer?.()
      },
      () => setSendingWhy(false),
    )
  }
  const extras = [
    ...(onContinueTopic
      ? [
          {
            id: 'continue',
            label: 'Continue from here (new topic)',
            icon: <MessageSquarePlus />,
            onSelect: onContinueTopic,
          },
        ]
      : []),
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
          onSelect: () => void copyToClipboard(plain, { copied: 'Answer copied' }),
        },
      ]
    : []
  const menu = next && extras.length > 0 && (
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
  )
  const reacted = bubbles !== null && (
    <ChatAnswerActions time={createdAt ? <Timestamp value={createdAt} /> : undefined}>
      {[...copyAction, ...(next ? [] : extras)].map((item) => (
        <IconButton
          key={item.id}
          label={item.label}
          variant="invisible"
          size="icon-xs"
          onClick={item.onSelect}
        >
          {item.icon}
        </IconButton>
      ))}
      {onAskAgain && (
        <IconButton
          label="Ask the same question again"
          variant="invisible"
          size="icon-xs"
          onClick={onAskAgain}
        >
          <RotateCcw aria-hidden />
        </IconButton>
      )}
      {menu}
    </ChatAnswerActions>
  )
  const actions = reacted || (
    <ChatAnswerActions time={createdAt ? <Timestamp value={createdAt} /> : undefined}>
      <AnswerActions
        groupDivider={next || undefined}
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
      {menu}
    </ChatAnswerActions>
  )
  if (!askingWhy && !(reactedDown && onBadAnswer)) return actions
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {actions}
      <QuickFeedbackCard
        sending={sendingWhy}
        canFix={canFix}
        onSend={sendWhy}
        onClose={() => {
          stopAsking()
          focusComposer?.()
        }}
      />
    </div>
  )
}
