import { AnswerActions, Button, type AnswerVote } from '@keboola/design'
import { Copy, Ellipsis } from '@keboola/design/icons'
import { useState } from 'react'
import { ChatAnswerActions, OverflowMenu, useLookNext, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import { copyText as copyToClipboard } from '../../patterns/useCopy'
import { useBubbleActions } from './bubbleActions'
import type { BadAnswer, SendBadAnswer } from './badAnswer'
import { QuickFeedbackCard } from './QuickFeedbackCard'
import { plainAnswerText } from './plainCopy'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<void>

export const AnswerFooter = ({
  copyText,
  question,
  turnId,
  onFeedback,
  answerItems,
  onBadAnswer,
  canFix = false,
  focusComposer,
}: {
  copyText: string
  question: string
  turnId: string | undefined
  onFeedback: SendFeedback
  answerItems: readonly OverflowMenuItem[]
  onBadAnswer?: SendBadAnswer
  canFix?: boolean
  focusComposer?: () => void
}) => {
  const next = useLookNext()
  const bubbles = useBubbleActions()
  const [vote, setVote] = useState<AnswerVote | null>(null)
  const [askingWhy, setAskingWhy] = useState(false)
  const [sendingWhy, setSendingWhy] = useState(false)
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
  const extras = answerItems.map((item) => ({
    id: item.label,
    label: item.label,
    icon: item.icon,
    onSelect: () => item.onSelect?.(),
  }))
  const menu = answerItems.length > 0 && (
    <OverflowMenu
      label="More actions"
      tooltip="More"
      items={answerItems.map(({ label, onSelect }) => ({ label, onSelect }))}
      trigger={
        <Button variant="invisible" size="icon-xs" aria-label="More actions">
          <Ellipsis aria-hidden />
        </Button>
      }
    />
  )
  const actions =
    bubbles === null ? (
      <ChatAnswerActions>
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
        />
        {next && menu}
      </ChatAnswerActions>
    ) : (
      menu && <ChatAnswerActions>{menu}</ChatAnswerActions>
    )
  const asking = askingWhy || (reactedDown && onBadAnswer !== undefined)
  if (!asking) return actions || null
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
