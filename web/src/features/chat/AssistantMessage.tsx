import { MessageBubble } from '@keboola/design'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { AnswerMarkdown } from './AnswerMarkdown'
import type { ChatMessage } from './model'
import { segmentsOf } from './segments'
import { StepRun } from './StepRun'

export interface AssistantIdentity {
  seed: string
  isDefault: boolean
}

export const AssistantMessage = ({
  message,
  identity,
}: {
  message: ChatMessage
  identity: AssistantIdentity
}) => {
  const live = message.streaming === true
  const segments = segmentsOf(message.parts)
  return (
    <MessageBubble
      variant="assistant"
      createdAt={message.createdAt}
      timestamp="visible"
      avatar={
        <AgentAvatar
          seed={identity.seed}
          size={24}
          kind={identity.isDefault ? 'default' : 'named'}
          state={live ? 'responding' : 'idle'}
        />
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        {segments.map((segment, index) =>
          segment.kind === 'steps' ? (
            <StepRun
              key={segment.key}
              parts={segment.parts}
              live={live}
              recovered={segments.slice(index + 1).some((later) => later.kind === 'text')}
            />
          ) : (
            <AnswerMarkdown
              key={segment.key}
              text={segment.text}
              streaming={live && index === segments.length - 1}
            />
          ),
        )}
      </div>
    </MessageBubble>
  )
}
