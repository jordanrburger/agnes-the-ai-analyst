import { AnswerActions, type AnswerVote } from '@keboola/design'
import { FilePlus, Zap } from '@keboola/design/icons'
import { useState } from 'react'
import { ChatAnswerActions, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { handAnswerToArtifact, handQuestionToAgentBuilder } from './answerHandoff'

export type SendFeedback = (turnId: string, vote: AnswerVote, comment?: string) => Promise<boolean>

export const AnswerFooter = ({
  createdAt,
  copyText,
  question,
  turnId,
  onFeedback,
  onAskAgain,
}: {
  createdAt?: string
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
    <ChatAnswerActions time={createdAt ? <Timestamp value={createdAt} /> : undefined}>
      <AnswerActions
        copyText={copyText}
        extraActions={
          copyText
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
    </ChatAnswerActions>
  )
}
