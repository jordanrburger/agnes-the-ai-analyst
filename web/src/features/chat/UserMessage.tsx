import { Avatar, ButtonInline, ClipboardButton, MessageBubble } from '@keboola/design'
import type { ChatMessage } from './model'
import { messageText } from './segments'

const COLLAPSE_AFTER_PX = 320

export interface Viewer {
  name: string | undefined
  email: string | undefined
}

export const UserMessage = ({
  message,
  viewer,
  onRetry,
  onDiscard,
}: {
  message: ChatMessage
  viewer: Viewer
  onRetry: (clientMsgId: string) => void
  onDiscard: (clientMsgId: string) => void
}) => {
  const clientMsgId = message.clientMsgId
  const failed = message.status === 'failed' && clientMsgId !== undefined
  const fromSomeoneElse = message.senderEmail !== undefined && message.senderEmail !== viewer.email
  const text = messageText(message.parts)
  return (
    <MessageBubble
      variant="user"
      createdAt={message.createdAt}
      timestamp="visible"
      status={message.status}
      onRetry={failed ? () => onRetry(clientMsgId) : undefined}
      author={fromSomeoneElse ? message.senderEmail : undefined}
      collapseAfterPx={COLLAPSE_AFTER_PX}
      avatar={
        <Avatar
          size={24}
          user={
            fromSomeoneElse ? { name: message.senderEmail, email: message.senderEmail } : viewer
          }
        />
      }
      actions={
        failed ? (
          <ButtonInline color="link" onClick={() => onDiscard(clientMsgId)}>
            Discard
          </ButtonInline>
        ) : (
          <ClipboardButton text={text} tooltip="Copy message" size="icon-xs" variant="invisible" />
        )
      }
    >
      <span className="tw:whitespace-pre-wrap">{text}</span>
    </MessageBubble>
  )
}
