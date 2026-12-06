import { useMemo } from 'react'
import { Button } from '@keboola/design'
import { ChatDock, chatColumn } from '../../patterns'
import { toast } from '../../patterns/toast'
import { errorStatus, type ChatApi } from '../chat/api'
import type { SendFeedback } from '../chat/AnswerFooter'
import type { Suggest } from '../chat/AssistantMessage'
import { DecisionView, type DecisionHandlers } from '../chat/DecisionView'
import { Transcript } from '../chat/Transcript'
import type { ChatSession } from '../chat/useChatSession'

const NO_ERRORED_PANES: ReadonlySet<string> = new Set()

export function AppAskThread({
  session,
  client,
  chatId,
  brand,
  responder,
  agentId,
  viewer,
  onPick,
  onSend,
  onCardSend,
  onAskAgain,
  onSetupEngine = null,
  unavailable,
  empty,
}: {
  session: ChatSession
  client: ChatApi
  chatId: string | null
  brand: string
  responder: string
  agentId: string | null
  viewer: { name: string | undefined; email: string | undefined }
  onPick: (text: string) => void
  onSend: (text: string) => void
  onCardSend: (text: string) => void
  onAskAgain: (() => void) | null
  onSetupEngine?: (() => void) | null
  unavailable: string | null
  empty: { about: string; starters: string[] }
}) {
  const feedback: SendFeedback = async (turnId, verdict, comment) => {
    if (!chatId) throw new Error('No conversation to send feedback to')
    try {
      await client.feedback(chatId, turnId, verdict, comment)
    } catch (error: unknown) {
      toast.warning(
        errorStatus(error) === 501
          ? 'Feedback needs the Postgres app-state backend.'
          : "Couldn't send feedback.",
      )
      throw error
    }
  }
  const suggest: Suggest = {
    disabled: unavailable !== null,
    disabledReason: unavailable ?? undefined,
    onPick: (text) => onPick(text),
    onSend,
    onCardSend,
    onResend: onSend,
    onSendAction: (text) => onSend(text),
  }
  const decisionHandlers: DecisionHandlers = {
    brand: responder,
    client,
    memory: false,
    onApproval: session.decide,
    onAdminChange: session.decideAdminChange,
    onAnswer: session.answer,
    onDismiss: session.dismissQuestion,
  }
  const identity = useMemo(
    () => ({ seed: agentId ?? brand, isDefault: agentId === null, name: responder }),
    [agentId, brand, responder],
  )
  const pending = Object.values(session.state.decisions).filter((card) => card.decision === null)
  if (!chatId && session.state.items.length === 0) {
    return (
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-y-auto tw:px-4 tw:py-4">
        <div className="tw:mx-auto tw:flex tw:w-full tw:flex-col tw:gap-3" style={chatColumn}>
          <p className="tw:text-sm tw:text-muted-foreground">{`${responder} can see ${empty.about}.`}</p>
          {unavailable === null && (
            <ul
              aria-label="Questions to start with"
              className="tw:m-0 tw:flex tw:list-none tw:flex-wrap tw:gap-2 tw:p-0"
            >
              {empty.starters.map((text) => (
                <li key={text}>
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => onSend(text)}
                  >
                    {text}
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    )
  }
  return (
    <>
      <Transcript
        chatKey={chatId}
        state={session.state}
        identity={identity}
        viewer={viewer}
        topNotice={session.topNotice}
        revalidating={session.revalidating}
        hasOlder={session.hasOlder}
        onOlder={session.loadOlder}
        onRetry={(clientMsgId) => {
          session.resend(clientMsgId)
        }}
        onDiscard={session.discard}
        onContinue={() => session.sendFromCard('continue')}
        pluginCheck={unavailable === null ? session.pluginCheck : null}
        onFeedback={feedback}
        onAskAgain={unavailable === null ? onAskAgain : null}
        onSetupEngine={onSetupEngine}
        onAskAgainMessage={unavailable === null ? session.askAgain : null}
        decisionHandlers={decisionHandlers}
        notes={{ client, chatId, agentId }}
        suggest={suggest}
        artifactCards={null}
        fileChips={null}
        citations={null}
        paneErrored={NO_ERRORED_PANES}
      />
      {pending.length > 0 && (
        <div
          className="chat-gutter tw:mx-auto tw:min-h-0 tw:w-full tw:shrink tw:overflow-y-auto tw:px-4 tw:pb-2"
          style={chatColumn}
        >
          <ChatDock label="Waiting for your answer">
            {pending.map((card) => (
              <DecisionView key={card.requestId} card={card} handlers={decisionHandlers} />
            ))}
          </ChatDock>
        </div>
      )}
    </>
  )
}
