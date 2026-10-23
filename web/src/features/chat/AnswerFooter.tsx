import { AnswerActions, Button, Tooltip, type AnswerVote } from '@keboola/design'
import { FilePlus, Zap } from '@keboola/design/icons'
import { useState } from 'react'
import { toast } from '../../patterns/toast'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<boolean>

export const AnswerFooter = ({
  copyText,
  question,
  turnId,
  onFeedback,
  onAskAgain,
}: {
  copyText: string
  question: string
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
      actions={
        copyText ? (
          <>
            <Tooltip tooltip="Save as artifact">
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label="Save as artifact"
                onClick={() => {
                  if (!handAnswerToArtifact(copyText, question)) {
                    toast.warning("Couldn't hand the answer to the new artifact form.")
                  }
                }}
              >
                <FilePlus />
              </Button>
            </Tooltip>
            <Tooltip tooltip="Make it an agent">
              <Button
                variant="invisible"
                size="icon-xs"
                aria-label="Make it an agent"
                onClick={() => {
                  if (!handQuestionToAgentBuilder(question)) {
                    toast.warning("Couldn't hand the question to the agent builder.")
                  }
                }}
              >
                <Zap />
              </Button>
            </Tooltip>
          </>
        ) : undefined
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
