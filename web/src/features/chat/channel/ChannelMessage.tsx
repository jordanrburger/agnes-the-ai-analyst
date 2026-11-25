import { ChatNotice, MessageBubble } from '@keboola/design'
import { PersonAvatar } from '../../../patterns/PersonAvatar'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { AnswerMarkdown } from '../AnswerMarkdown'
import type { ChannelMessage as Message } from './channelApi'
import { systemText } from './channelCopy'
import type { MentionKind } from './mentions'
import { PersonBody } from './PersonBody'

export const ChannelMessage = ({
  message,
  agentName,
  agentId,
  viewerId,
  viewerEmail,
  targets,
}: {
  message: Message
  agentName: string
  agentId: string
  viewerId: string | null
  viewerEmail: string | undefined
  targets: ReadonlyMap<string, MentionKind>
}) => {
  if (message.author_kind === 'system') {
    return <ChatNotice tone="info">{systemText(message.body, message.subject_name)}</ChatNotice>
  }
  if (message.author_kind === 'agent') {
    return (
      <MessageBubble
        variant="assistant"
        createdAt={message.created_at}
        timestamp="visible"
        author={message.agent_name || agentName}
        avatar={<AgentAvatar seed={message.agent_id || agentId} size={24} />}
      >
        <AnswerMarkdown text={message.body} streaming={false} rawSvg />
      </MessageBubble>
    )
  }
  const own = Boolean(message.author_user_id) && message.author_user_id === viewerId
  const author = own ? 'You' : message.author_name || 'Someone'
  return (
    <MessageBubble
      variant="user"
      createdAt={message.created_at}
      timestamp="visible"
      author={author}
      avatar={
        <PersonAvatar
          aria-hidden
          size={24}
          user={{
            name: own ? undefined : (message.author_name ?? undefined),
            email: own ? viewerEmail : undefined,
          }}
        />
      }
    >
      <PersonBody text={message.body} targets={targets} />
    </MessageBubble>
  )
}
