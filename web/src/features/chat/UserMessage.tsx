import { Avatar, ButtonInline, ClipboardButton, MessageBubble } from '@keboola/design'
import type { ChatApi } from './api'
import { dayChip } from './dayContext'
import type { ChatMessage } from './model'
import { OriginalText } from './OriginalText'
import { messageText } from './segments'
import { SentAttachments } from './SentAttachments'
import { userBlocks } from './userBlocks'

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
  const clientMsgId = message.clientMsgId
  const failed = message.status === 'failed' && clientMsgId !== undefined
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
      (blocks.askContext ? 1 : 0) >
    0
  return (
    <MessageBubble
      variant="user"
      createdAt={message.createdAt}
      timestamp="visible"
      status={message.status}
      onRetry={failed ? () => onRetry(clientMsgId) : undefined}
      author={fromSomeoneElse ? message.senderEmail : undefined}
      collapseAfterPx={COLLAPSE_AFTER_PX}
      quote={blocks.quote ?? message.quote}
      avatar={
        fromSomeoneElse ? (
          <Avatar
            aria-hidden
            size={24}
            user={{ name: message.senderEmail, email: message.senderEmail }}
          />
        ) : (
          <span role="img" aria-label="You" className="tw:inline-flex">
            <Avatar aria-hidden size={24} user={viewer} />
          </span>
        )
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
        {blocks.rewritten && <OriginalText text={text} />}
      </div>
    </MessageBubble>
  )
}
