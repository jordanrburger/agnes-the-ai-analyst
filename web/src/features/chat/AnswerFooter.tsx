import { AnswerActions, type AnswerVote } from '@keboola/design'
import { useState } from 'react'
import { toast } from '../../patterns/toast'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<boolean>

export const AnswerFooter = ({
  copyText,
  turnId,
  onFeedback,
  onAskAgain,
}: {
  copyText: string
  turnId: string | undefined
  onFeedback: SendFeedback
  onAskAgain: (() => void) | undefined
}) => {
  const [vote, setVote] = useState<AnswerVote | null>(null)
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
