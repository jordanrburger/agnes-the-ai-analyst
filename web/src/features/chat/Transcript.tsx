import type { ReadPrivateDocumentQuery } from './PrivateDocumentAnswers'
import type { ApiClient } from '../../api/client'
import { ChatThinking, ChatTimeMark, chatReading } from '../../patterns'
import { JumpToLatest } from '@keboola/design'
import { Fragment, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { activityLabel, activityMoment } from './activityLabel'
import { AgentExchangeLine } from './AgentExchangeLine'
import { isAutomaticMessage } from './automaticMessage'
import { exchangePlan } from './agentExchange'
import type { SendFeedback } from './AnswerFooter'
import type { SendBadAnswer } from './badAnswer'
import {
  AssistantMessage,
  type ViewAsk,
  type ArtifactCards,
  type AssistantIdentity,
  type Suggest,
} from './AssistantMessage'
import type { Citations } from './citation'
import { ContextClearedDivider } from './ContextClearedDivider'
import { ContinuedFromDivider } from './ContinuedFromDivider'
import { AdminChangeDoneRow } from './AdminChangeDoneRow'
import type { DecisionHandlers } from './DecisionView'
import type { FileChipsContext } from './FileChips'
import type { ChatNotice, ContinuedFrom, TranscriptItem, TranscriptState } from './model'
import { askedBefore, questionBefore, replyAfter } from './answerHandoff'
import type { DocumentPreview } from './documentPreview'
import type { PinToHome } from './pinHome'
import { NoticeRow, type PluginCheckActions } from './NoticeRow'
import type { OpenDataApp } from './DataAppRows'
import type { NotesContext } from './notesContext'
import { END, placeRuns, postedRunId } from './runCards'
import { RunCardSlot } from './RunCardSlot'
import type { RunCardView } from './useRunCards'
import { standingByMessage } from './standing'
import { StandingLine } from './StandingLine'
import { useProgressive } from './useProgressive'
import { useStickToBottom } from './useStickToBottom'
import { askNotSentYet } from './transcriptReducer'
import { waitingOn } from './waitingOn'
import type { ScheduleProposalsClient } from '../schedule-proposals/api'
import type { SettingsChangesClient } from '../settings-changes/api'
import type { ConversationalAgentsClient } from '../conversational-agents/api'
import type { ChatConnectionsClient } from '../chat-connections/api'
import type { WorkflowRunCardClient } from '../workflow-run-card/api'
import type { PackageAccessClient } from '../package-access/api'
import { timeMarks } from './timeMarks'
import { UserMessage, type Viewer } from './UserMessage'
import { AnswerBubblesContext } from './TextBubble'
import { PICKED_PREFIX } from '../chat-connections/pickedCards'
import { useBrand } from '../../brand'

const OLDER_TRIGGER_PX = 160
const OVERFLOW_SLACK_PX = 40

export interface TranscriptProps {
  chatKey: string | null
  state: TranscriptState
  identity: AssistantIdentity
  viewer: Viewer
  topNotice: ChatNotice | null
  revalidating: boolean
  hasOlder: boolean
  onOlder: () => void
  onRetry: (clientMsgId: string) => void
  onDiscard: (clientMsgId: string) => void
  onContinue: (() => void) | null
  pluginCheck?: PluginCheckActions | null
  onFeedback: SendFeedback
  onAskAgain: (() => void) | null
  onSetupEngine?: (() => void) | null
  onAskAgainMessage?: ((clientMsgId: string) => void) | null
  decisionHandlers: DecisionHandlers
  notes: NotesContext
  suggest: Suggest | null
  artifactCards: ArtifactCards | null
  scheduleProposals?: ScheduleProposalsClient
  settingsChanges?: SettingsChangesClient
  conversationalAgents?: ConversationalAgentsClient
  chatConnections?: ChatConnectionsClient
  workflowRunCards?: WorkflowRunCardClient
  readPrivateDocumentQuery?: ReadPrivateDocumentQuery
  packageAccess?: PackageAccessClient
  fileChips: FileChipsContext | null
  citations: Citations | null
  documentPreview?: DocumentPreview
  paneErrored: ReadonlySet<string>
  onOpenApp?: OpenDataApp
  pinToHome?: PinToHome
  runCards?: readonly RunCardView[]
  runCardApi?: ApiClient
  onRunDetails?: (runId: string) => void
  onBadAnswer?: SendBadAnswer
  canFixAnswer?: boolean
  resultOnly?: boolean
  waitingLabel?: string | null
  onContinueTopic?: (turnId: string) => void
  onOpenContinuedSource?: (continued: ContinuedFrom) => void
  answerBubbles?: boolean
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

const queuedMessages = (state: TranscriptState) => {
  const queued = new Set<string>()
  if (!state.turnInFlight) return queued
  const pending = new Set(state.queuedTurnIds ?? [])
  let busy = false
  for (const item of state.items) {
    if (item.kind !== 'message' || item.message.role !== 'user' || item.message.steering) continue
    const { message } = item
    if (message.stopConfirmed || message.status === 'failed') continue
    const turnId = message.turnId
    if (message.waiting || (busy && turnId !== undefined && pending.has(turnId)))
      queued.add(message.id)
    if (turnId !== undefined && (turnId === state.activeTurnId || pending.has(turnId))) busy = true
  }
  return queued
}

const thinkingSlot = (items: readonly TranscriptItem[], queued: ReadonlySet<string>) => {
  let start = items.length
  while (start > 0) {
    const item = items[start - 1]
    if (item?.kind !== 'message' || item.message.role !== 'user' || item.message.steering) break
    start -= 1
  }
  for (let index = start; index < items.length; index += 1) {
    const item = items[index]
    if (item?.kind === 'message' && queued.has(item.message.id)) return index
  }
  return items.length
}

const lastIndexOf = (items: readonly TranscriptItem[], role: 'user' | 'assistant') => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const item = items[i]
    if (
      item?.kind === 'message' &&
      item.message.role === role &&
      !item.message.id.startsWith(PICKED_PREFIX)
    )
      return i
  }
  return -1
}

const itemKey = (item: TranscriptItem | undefined) =>
  item
    ? item.kind === 'notice'
      ? item.notice.id
      : item.kind === 'cleared'
        ? `cleared-${item.cleared.id}`
        : item.kind === 'continued'
          ? `continued-${item.continued.id}`
          : item.kind === 'admin_change_done'
            ? `admin-change-done-${item.requestId}`
            : item.message.id
    : ''

const POINTER_FOCUS_MS = 100

const lastClearedIndex = (items: readonly TranscriptItem[]) => {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    if (items[i]?.kind === 'cleared') return i
  }
  return -1
}

export const Transcript = ({
  chatKey,
  state,
  identity,
  viewer,
  topNotice,
  revalidating,
  hasOlder,
  onOlder,
  onRetry,
  onDiscard,
  onContinue,
  pluginCheck = null,
  onFeedback,
  onAskAgain,
  onSetupEngine = null,
  onAskAgainMessage = null,
  decisionHandlers,
  notes,
  suggest,
  artifactCards,
  scheduleProposals,
  settingsChanges,
  conversationalAgents,
  chatConnections,
  workflowRunCards,
  readPrivateDocumentQuery,
  packageAccess,
  fileChips,
  citations,
  documentPreview,
  paneErrored,
  onOpenApp,
  pinToHome,
  runCards = [],
  runCardApi,
  onRunDetails,
  onBadAnswer,
  canFixAnswer = false,
  onContinueTopic,
  onOpenContinuedSource,
  resultOnly = false,
  waitingLabel = null,
  answerBubbles = false,
}: TranscriptProps) => {
  const brand = useBrand()
  const tail = state.items[state.items.length - 1]
  const busy =
    tail?.kind === 'message' && (tail.message.streaming === true || tail.message.role === 'user')
  const suggestRef = useRef(suggest)
  suggestRef.current = suggest
  const viewBlocked = suggest?.disabled
    ? (suggest.disabledReason ?? 'Not available in this chat')
    : busy
      ? `Wait for ${brand.full} to finish this answer`
      : undefined
  const canAsk = suggest !== null && suggest !== undefined
  const viewAsk = useMemo<ViewAsk | undefined>(
    () =>
      canAsk
        ? {
            send: (text) => {
              const current = suggestRef.current
              if (!current) return
              if (current.onSend) current.onSend(text)
              else current.onPick(text, null)
            },
            focus: () => suggestRef.current?.onFocus?.(),
            blockedReason: viewBlocked,
          }
        : undefined,
    [canAsk, viewBlocked],
  )
  const standing = useMemo(
    () => standingByMessage(state.items, state.liveStanding),
    [state.items, state.liveStanding],
  )
  const exchanges = useMemo(() => exchangePlan(state.items), [state.items])
  const marks = useMemo(() => timeMarks(state.items), [state.items])
  const placedRuns = useMemo(
    () =>
      placeRuns(
        runCards.map((view) => view.entry),
        state.items,
      ),
    [runCards, state.items],
  )
  const viewByKey = useMemo(
    () => new Map(runCards.map((view) => [view.entry.key, view])),
    [runCards],
  )
  const sent = state.items.filter((i) => i.kind === 'message' && i.message.role === 'user').length
  const { ref, atBottom, scrollable, onScroll, jump, reveal } = useStickToBottom(
    state,
    sent,
    chatKey,
  )
  const { hidden, flush } = useProgressive(state.items.length, chatKey)
  const pointedAt = useRef(-Infinity)
  const clearedAt = lastClearedIndex(state.items)
  const lastCleared = state.items[clearedAt]
  const clearedId = lastCleared?.kind === 'cleared' ? lastCleared.cleared.id : null
  const [expandedFor, setExpandedFor] = useState<string | null>(null)
  const expanded = clearedId !== null && expandedFor === clearedId
  const hideAbove = clearedId !== null && !expanded
  const from = hideAbove ? Math.max(hidden, clearedAt) : hidden
  const hasEarlier = clearedAt > 0 || hasOlder
  const toggleEarlier =
    clearedId !== null && hasEarlier ? () => setExpandedFor(expanded ? null : clearedId) : null
  const cardsAt = (slot: number | typeof END) =>
    [...placedRuns]
      .filter(([at]) =>
        slot === END || at === END
          ? at === slot
          : slot === from
            ? at <= from && (!hideAbove || at > clearedAt)
            : at === slot,
      )
      .flatMap(([, entries]) => entries)
      .flatMap((entry) => {
        const view = viewByKey.get(entry.key)
        return view ? [<RunCardSlot key={`run-${entry.key}`} view={view} api={runCardApi} />] : []
      })
  const thinking =
    state.turnInFlight && !isAnswering(state) && waitingOn(state) === null && !askNotSentYet(state)
  const waiting = state.activity?.kind === 'tool_input' ? null : waitingLabel
  const queued = queuedMessages(state)
  const slot = thinkingSlot(state.items, queued)
  const thinkingAt = slot >= from ? slot : state.items.length
  const before = state.items[thinkingAt - 1]
  const ownStatus =
    before?.kind === 'message' &&
    before.message.role === 'assistant' &&
    before.message.streaming === true
  const thinkingLine = thinking && !ownStatus && (
    <ChatThinking
      label={waiting ?? activityLabel(state.activity)}
      moment={waiting ? 'connecting' : activityMoment(state.activity)}
    />
  )
  const shown = state.items.slice(from)
  const lastUser = lastIndexOf(state.items, 'user')
  const lastAnswer = lastIndexOf(state.items, 'assistant')
  const anchor = useRef({ first: '', height: 0 })
  const wasAnswering = useRef(false)
  const answerLive = isAnswering(state)

  useLayoutEffect(() => {
    if (answerLive) {
      wasAnswering.current = true
      return
    }
    if (!wasAnswering.current || state.turnInFlight) return
    wasAnswering.current = false
    const el = ref.current
    const last = state.items[state.items.length - 1]
    const endsOnAnswer = last?.kind === 'message' && last.message.role === 'assistant'
    if (!atBottom || !el || !endsOnAnswer) return
    const answers = el.querySelectorAll<HTMLElement>('[data-answer]')
    const answer = answers[answers.length - 1]
    reveal(
      answer?.querySelector<HTMLElement>('[data-answer-text]:not([data-answer-update])') ??
        answer ??
        null,
    )
  })

  useLayoutEffect(() => {
    const el = ref.current
    if (!el) return
    const first = itemKey(shown[0])
    const before = anchor.current
    if (before.first && first !== before.first && !atBottom) {
      el.scrollTop += el.scrollHeight - before.height
    }
    anchor.current = { first, height: el.scrollHeight }
  })

  const nearTop = () => {
    const el = ref.current
    if (!el) return false
    return el.scrollTop < OLDER_TRIGGER_PX || el.scrollHeight <= el.clientHeight + OVERFLOW_SLACK_PX
  }

  useLayoutEffect(() => {
    if (hidden === 0 && hasOlder && !hideAbove && nearTop()) onOlder()
  })

  const renderItem = (item: TranscriptItem, index: number) => {
    if (item.kind === 'cleared') {
      return (
        <ContextClearedDivider
          key={itemKey(item)}
          expanded={expanded}
          onToggle={index === clearedAt ? toggleEarlier : null}
          reason={item.cleared.reason}
        />
      )
    }
    if (item.kind === 'admin_change_done') {
      return <AdminChangeDoneRow key={itemKey(item)} item={item} />
    }
    if (item.kind === 'continued') {
      const continued = item.continued
      return (
        <ContinuedFromDivider
          key={itemKey(item)}
          continued={continued}
          onView={onOpenContinuedSource ? () => onOpenContinuedSource(continued) : null}
        />
      )
    }
    if (item.kind === 'notice') {
      return (
        <NoticeRow
          key={item.notice.id}
          inline
          notice={item.notice}
          onContinue={index > lastUser ? onContinue : null}
          pluginCheck={index > lastUser ? pluginCheck : null}
          onRetry={
            index <= lastUser
              ? null
              : item.notice.resendId
                ? () => onRetry(item.notice.resendId ?? '')
                : item.notice.askAgainId && onAskAgainMessage
                  ? () => onAskAgainMessage(item.notice.askAgainId ?? '')
                  : onAskAgain
          }
          onSetupEngine={onSetupEngine}
        />
      )
    }
    const step = exchanges[index]
    const message = step?.message ?? item.message
    const rowsAt = step?.rowsAt
    if (message.role === 'user')
      return (
        <Fragment key={message.id}>
          {(step?.rows ?? []).map((exchange) => (
            <AgentExchangeLine key={exchange.key} exchange={exchange} identity={identity} />
          ))}
          {!step?.hidden && !isAutomaticMessage(message, viewer) && (
            <UserMessage
              message={
                queued.has(message.id) &&
                !message.waiting &&
                message.status !== 'sending' &&
                !message.stopConfirmed
                  ? { ...message, waiting: true }
                  : message
              }
              viewer={viewer}
              onRetry={onRetry}
              onDiscard={onDiscard}
            />
          )}
          {(standing.get(message.persistedId ?? message.id) ?? []).map((event) => (
            <StandingLine key={event.revisionId} event={event} context={notes} />
          ))}
        </Fragment>
      )
    const answer = (
      <div key={message.id} data-answer className="tw:empty:hidden">
        <AssistantMessage
          key={message.id}
          message={message}
          onRunDetails={
            message.producerRunId && onRunDetails
              ? () => onRunDetails(message.producerRunId!)
              : undefined
          }
          identity={identity}
          onFeedback={onFeedback}
          latest={index === lastAnswer}
          failed={
            message.status === 'failed' ||
            (() => {
              const next = state.items[index + 1]
              return next?.kind === 'notice' && next.notice.retry === true
            })()
          }
          question={message.producerRunId ? '' : questionBefore(state.items, index)}
          asked={message.producerRunId ? '' : askedBefore(state.items, index)}
          replyAfter={replyAfter(state.items, index)}
          decisions={state.decisions}
          decisionHandlers={decisionHandlers}
          suggest={index === lastAnswer && index > lastUser && suggest ? suggest : undefined}
          viewAsk={viewAsk}
          artifactCards={artifactCards ?? undefined}
          scheduleProposals={scheduleProposals}
          settingsChanges={settingsChanges}
          conversationalAgents={conversationalAgents}
          chatConnections={chatConnections}
          workflowRunCards={workflowRunCards}
          readPrivateDocumentQuery={readPrivateDocumentQuery}
          packageAccess={packageAccess}
          chatId={notes.chatId ?? undefined}
          fileChips={fileChips ?? undefined}
          citations={citations ?? undefined}
          documentPreview={documentPreview}
          paneErrored={paneErrored}
          onOpenApp={onOpenApp}
          pinToHome={pinToHome}
          onBadAnswer={onBadAnswer}
          canFix={canFixAnswer && index === lastAnswer && !message.producerRunId}
          onContinueTopic={
            onContinueTopic && message.turnId && !message.producerRunId
              ? () => onContinueTopic(message.turnId!)
              : undefined
          }
          resultOnly={resultOnly}
          exchangeAt={
            rowsAt && rowsAt.size > 0
              ? (toolUseId) => {
                  const exchange = rowsAt.get(toolUseId)
                  return exchange ? (
                    <AgentExchangeLine exchange={exchange} identity={identity} />
                  ) : null
                }
              : undefined
          }
        />
      </div>
    )
    const runId = postedRunId(message)
    return runId ? (
      <div key={message.id} data-run-ids={runId}>
        {answer}
      </div>
    ) : (
      answer
    )
  }

  const frame = (
    <div className="chat-transcript-frame tw:relative tw:flex tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden">
      <div
        ref={ref}
        onScroll={() => {
          onScroll()
          if (!nearTop()) return
          if (hidden > (hideAbove ? clearedAt : 0)) flush()
          else if (hasOlder && !hideAbove) onOlder()
        }}
        data-answer-bubbles={answerBubbles ? '' : undefined}
        className={`chat-gutter chat-transcript tw:relative tw:flex-1 tw:overflow-y-auto tw:px-4 tw:py-6 tw:transition-opacity ${revalidating ? 'tw:opacity-70' : ''}`}
        role="log"
        tabIndex={scrollable ? 0 : -1}
        onPointerDown={() => {
          pointedAt.current = performance.now()
        }}
        onPointerUp={() => {
          pointedAt.current = performance.now()
        }}
        onKeyDown={() => {
          pointedAt.current = -Infinity
        }}
        onFocus={(event) => {
          if (event.target !== event.currentTarget) return
          const pointed = performance.now() - pointedAt.current < POINTER_FOCUS_MS
          pointedAt.current = -Infinity
          if (pointed) event.currentTarget.dataset.pointerFocus = ''
          else delete event.currentTarget.dataset.pointerFocus
        }}
        onBlur={(event) => {
          if (event.target === event.currentTarget) delete event.currentTarget.dataset.pointerFocus
        }}
        aria-live="polite"
        aria-label="Messages"
        aria-busy={revalidating || hidden > 0}
        inert={revalidating}
      >
        <div className="tw:mx-auto tw:flex tw:flex-col tw:gap-6" style={chatReading}>
          {topNotice && (
            <NoticeRow
              notice={topNotice}
              onContinue={null}
              onRetry={null}
              onSetupEngine={onSetupEngine}
            />
          )}
          {shown.map((item, offset) => (
            <Fragment key={itemKey(item)}>
              {offset + from === thinkingAt && thinkingLine}
              {cardsAt(offset + from)}
              {marks.has(offset + from) && <ChatTimeMark value={marks.get(offset + from) ?? ''} />}
              {renderItem(item, offset + from)}
            </Fragment>
          ))}
          {cardsAt(END)}
          {thinkingAt === state.items.length && thinkingLine}
        </div>
      </div>
      <JumpToLatest
        visible={!atBottom}
        working={state.turnInFlight}
        onClick={jump}
        label="Latest"
        className="chat-jump-latest tw:absolute tw:bottom-2 tw:left-1/2 tw:-translate-x-1/2"
      />
    </div>
  )
  return (
    <AnswerBubblesContext.Provider value={answerBubbles}>{frame}</AnswerBubblesContext.Provider>
  )
}
