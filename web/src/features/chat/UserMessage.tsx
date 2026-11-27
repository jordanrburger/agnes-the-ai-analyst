import { ButtonInline, ChatNotice, MessageBubble } from '@keboola/design'
import { ChatInlineNotice, useLookNext } from '../../patterns'
import type { ChatApi } from './api'
import { dayChip } from './dayContext'
import type { ChatMessage } from './model'
import { OriginalText } from './OriginalText'
import { messageText } from './segments'
import { SentAttachments } from './SentAttachments'
import { userBlocks } from './userBlocks'
import { steeringCopy } from './steering'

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
  client,
  chatId,
}: {
  message: ChatMessage
  viewer: Viewer
  onRetry: (clientMsgId: string) => void
  onDiscard: (clientMsgId: string) => void
  client: ChatApi
  chatId: string | null
}) => {
  const next = useLookNext()
  const clientMsgId = message.clientMsgId
  const failed = !message.steering && message.status === 'failed' && clientMsgId !== undefined
  const fromSomeoneElse = message.senderEmail !== undefined && message.senderEmail !== viewer.email
  const text = messageText(message.parts)
  const parsed = userBlocks(text)
  const blocks = {
    ...parsed,
    about: parsed.about ?? (message.about ? dayChip(message.about) : null),
  }
  const echoArtifacts = message.attachedArtifacts ?? []
  const chips =
    blocks.artifacts.length +
      echoArtifacts.length +
      blocks.files.length +
      (blocks.run ? 1 : 0) +
      (blocks.about ? 1 : 0) +
      (blocks.askContext ? 1 : 0) +
      (blocks.view ? 1 : 0) >
    0
  return (
    <MessageBubble
      variant="user"
      createdAt={message.createdAt}
      status={message.steering ? undefined : message.status}
      onRetry={failed ? () => onRetry(clientMsgId) : undefined}
      author={fromSomeoneElse ? message.senderEmail : undefined}
      collapseAfterPx={COLLAPSE_AFTER_PX}
      quote={
        blocks.replyTo !== null ? (
          <span className="tw:line-clamp-2" title={blocks.replyTo}>
            {blocks.replyTo}
          </span>
        ) : (
          (blocks.quote ?? message.quote)
        )
      }
      actions={
        failed ? (
          <ButtonInline color="link" onClick={() => onDiscard(clientMsgId)}>
            Discard
          </ButtonInline>
        ) : undefined
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-2">
        {chips && (
          <SentAttachments
            blocks={blocks}
            echoArtifacts={echoArtifacts}
            client={client}
            chatId={chatId}
            createdAt={message.createdAt}
          />
        )}
        {blocks.question && <span className="tw:whitespace-pre-wrap">{blocks.question}</span>}
        {message.stopConfirmed &&
          !message.steering &&
          (next ? (
            <ChatInlineNotice tone="stopped">Stopped</ChatInlineNotice>
          ) : (
            <ChatNotice tone="info">Stopped</ChatNotice>
          ))}
        {message.waiting && !message.stopConfirmed && !failed && (
          <ChatNotice tone="info">Waiting</ChatNotice>
        )}
        {blocks.rewritten && <OriginalText text={text} />}
        {message.steering && (
          <ChatNotice
            tone={
              message.steering.status === 'rejected' || message.steering.status === 'unconfirmed'
                ? 'warn'
                : 'info'
            }
          >
            {steeringCopy(message.steering)}
          </ChatNotice>
        )}
      </div>
    </MessageBubble>
  )
}
