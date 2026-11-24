import { MessageBubble } from '@keboola/design'
import { AppLink } from '../../patterns'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { activityLabel } from '../chat/activityLabel'
import { splitAskContext } from '../chat/askContextBlock'
import type { ChatMessage } from '../chat/model'
import { NoticeRow } from '../chat/NoticeRow'
import { messageText } from '../chat/segments'
import { useStickToBottom } from '../chat/useStickToBottom'
import type { ChatSession } from '../chat/useChatSession'

function UserTurn({ message, session }: { message: ChatMessage; session: ChatSession }) {
  const raw = messageText(message.parts)
  const question = splitAskContext(raw)?.question ?? raw
  const id = message.clientMsgId
  const failed = message.status === 'failed' && id !== undefined
  return (
    <MessageBubble
      variant="user"
      createdAt={message.createdAt}
      status={message.status}
      onRetry={failed ? () => session.resend(id) : undefined}
    >
      <span className="tw:whitespace-pre-wrap">{question}</span>
    </MessageBubble>
  )
}

function AnswerTurn({ message, working }: { message: ChatMessage; working: string | null }) {
  const text = messageText(message.parts)
  return (
    <MessageBubble variant="assistant" createdAt={message.createdAt}>
      {text ? (
        <AnswerMarkdown text={text} streaming={message.streaming === true} />
      ) : (
        <span className="tw:text-muted-foreground">{working ?? 'Thinking…'}</span>
      )}
    </MessageBubble>
  )
}

export function AppAskThread({
  session,
  chatId,
  brand,
  fullChatLink = true,
}: {
  session: ChatSession
  chatId: string | null
  brand: string
  fullChatLink?: boolean
}) {
  const { state } = session
  const follow = useStickToBottom(state, state.items.length)
  const working = state.turnInFlight ? activityLabel(state.activity) : null
  const waiting = Object.values(state.decisions).some((card) => card.decision === null)
  return (
    <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">
      <div
        ref={follow.ref}
        onScroll={follow.onScroll}
        role="log"
        aria-live="polite"
        aria-label="Conversation about this app"
        className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:gap-4 tw:overflow-y-auto tw:py-3"
      >
        {state.items.map((item) => {
          if (item.kind === 'notice') {
            const resend = item.notice.resendId
            return (
              <NoticeRow
                key={item.notice.id}
                notice={item.notice}
                onContinue={null}
                onRetry={resend ? () => session.resend(resend) : null}
                inline
              />
            )
          }
          if (item.kind !== 'message') return null
          return item.message.role === 'user' ? (
            <UserTurn key={item.message.id} message={item.message} session={session} />
          ) : (
            <AnswerTurn key={item.message.id} message={item.message} working={working} />
          )
        })}
        {state.turnInFlight &&
          !state.items.some(
            (item) =>
              item.kind === 'message' &&
              item.message.role === 'assistant' &&
              item.message.streaming,
          ) && <span className="tw:text-muted-foreground">{working ?? 'Thinking…'}</span>}
      </div>
      {waiting && chatId && (
        <p className="tw:py-2 tw:text-sm tw:text-muted-foreground">
          {brand} is waiting for your decision on a step. Answer it in the{' '}
          <AppLink href={`/chat?session=${encodeURIComponent(chatId)}`}>full chat</AppLink>.
        </p>
      )}
      {chatId && fullChatLink && (
        <p className="tw:border-t tw:py-2 tw:text-sm">
          <AppLink href={`/chat?session=${encodeURIComponent(chatId)}`}>
            Open in the full chat
          </AppLink>
        </p>
      )}
    </div>
  )
}
