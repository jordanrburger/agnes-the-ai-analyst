import { MessageBubble } from '@keboola/design'
import { useRouter } from '@tanstack/react-router'
import { ChatThinking, chatColumn } from '../../patterns'
import { ChatThreadHeader } from '../../patterns/ChatThread'
import { peekHomeAsk } from '../../patterns/askHandoff'
import { handoffSends } from './useBootHandoffs'
import { peekComposerDraft } from './useComposerDraft'
import { userBlocks } from './userBlocks'

export function ChatHandoffPending() {
  const email = useRouter().options.context.bootstrap?.user.email ?? ''
  const ask = peekHomeAsk()
  const chatId = ask?.session ?? null
  const sending = ask !== null && handoffSends(ask, chatId, peekComposerDraft(email, chatId))
  const question = sending ? userBlocks(ask.text).question : ''
  return (
    <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
      {question && (
        <div className="chat-gutter tw:px-4 tw:pt-4">
          <ChatThreadHeader title={question.split('\n')[0]?.slice(0, 80) ?? ''} chip={null} />
        </div>
      )}
      {question && (
        <div className="chat-gutter chat-transcript tw:flex-1 tw:px-4 tw:py-6">
          <div className="tw:mx-auto tw:flex tw:flex-col tw:gap-6" style={chatColumn}>
            <MessageBubble variant="user" status="sending" createdAt={new Date().toISOString()}>
              <span className="tw:whitespace-pre-wrap">{question}</span>
            </MessageBubble>
            <ChatThinking label="Thinking…" />
          </div>
        </div>
      )}
    </div>
  )
}
