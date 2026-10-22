import { JumpToLatest, ThinkingIndicator } from '@keboola/design'
import { activityLabel } from './activityLabel'
import { AssistantMessage, type AssistantIdentity } from './AssistantMessage'
import type { TranscriptState } from './model'
import { NoticeRow } from './NoticeRow'
import { useStickToBottom } from './useStickToBottom'
import { UserMessage, type Viewer } from './UserMessage'

export interface TranscriptProps {
  state: TranscriptState
  identity: AssistantIdentity
  viewer: Viewer
  onRetry: (clientMsgId: string) => void
  onDiscard: (clientMsgId: string) => void
  onContinue: (() => void) | null
}

const isAnswering = (state: TranscriptState) => {
  const last = state.items[state.items.length - 1]
  return (
    last?.kind === 'message' &&
    last.message.role === 'assistant' &&
    last.message.streaming === true &&
    last.message.parts.length > 0 &&
    state.activity === null
  )
}

export const Transcript = ({
  state,
  identity,
  viewer,
  onRetry,
  onDiscard,
  onContinue,
}: TranscriptProps) => {
  const sent = state.items.filter((i) => i.kind === 'message' && i.message.role === 'user').length
  const { ref, atBottom, onScroll, jump } = useStickToBottom(state, sent)
  const thinking = state.turnInFlight && !isAnswering(state)
  return (
    <div className="tw:relative tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
      <div
        ref={ref}
        onScroll={onScroll}
        className="tw:relative tw:flex-1 tw:overflow-y-auto tw:px-4 tw:py-6"
        role="log"
        aria-live="polite"
        aria-label="Messages"
      >
        <div className="tw:mx-auto tw:flex tw:max-w-4xl tw:flex-col tw:gap-6">
          {state.items.map((item) => {
            if (item.kind === 'notice') {
              return <NoticeRow key={item.notice.id} notice={item.notice} onContinue={onContinue} />
            }
            const { message } = item
            return message.role === 'user' ? (
              <UserMessage
                key={message.id}
                message={message}
                viewer={viewer}
                onRetry={onRetry}
                onDiscard={onDiscard}
              />
            ) : (
              <AssistantMessage key={message.id} message={message} identity={identity} />
            )
          })}
          {thinking && <ThinkingIndicator label={activityLabel(state.activity)} />}
        </div>
      </div>
      <JumpToLatest
        visible={!atBottom}
        working={state.turnInFlight}
        onClick={jump}
        label="Latest"
        className="tw:absolute tw:bottom-2 tw:left-1/2 tw:-translate-x-1/2"
      />
    </div>
  )
}
