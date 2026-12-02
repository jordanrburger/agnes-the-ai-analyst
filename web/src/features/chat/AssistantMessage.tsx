import { PrivateDocumentAnswers, type ReadPrivateDocumentQuery } from './PrivateDocumentAnswers'
import { Fragment, type ReactNode, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { formatNumber } from '../../patterns/numberFormat'
import { MessageBubble } from '@keboola/design'
import { Info, MessageSquarePlus, Pin } from '@keboola/design/icons'
import {
  ChatAnswerFrame,
  ChatSuggestions,
  ChatThinking,
  useLookNext,
  type OverflowMenuItem,
} from '../../patterns'
import { AgentQuestionCard } from './AgentQuestionCard'
import { isMessageCall } from './messageCall'
import { notesOf } from './userNotes'
import { UserNoteLine } from './UserNoteLine'
import { AnswerFooter, type SendFeedback } from './AnswerFooter'
import { CantHelpCard } from './CantHelpCard'
import type { SendBadAnswer } from './badAnswer'
import { lastPinCandidate, type PinToHome } from './pinHome'
import { AnswerProvenance } from './AnswerProvenance'
import { answerShows } from './answerShows'
import type { Citations } from './citation'
import { DataAppNotes } from './DataAppNotes'
import { DataAppRows, type OpenDataApp } from './DataAppRows'
import { dataAppsOf } from './dataApp'
import { linkArtifactIds } from './sources'
import { AnswerMarkdown } from './AnswerMarkdown'
import { AnswerCardBody, cardBubbleTargets } from './AnswerCardBody'
import { cardOf, linkBulletSources } from './answerCard'
import { ArtifactCard } from './ArtifactCard'
import { chipFilesOf, FileChips, type FileChipsContext } from './FileChips'
import { artifactResultOf } from './artifactResult'
import { scheduleProposalOf } from './scheduleProposalResult'
import { createdAgentOf } from './createdAgentResult'
import { CreatedAgentLink } from './CreatedAgentLink'
import { ShareChangeCard } from './ShareChangeCard'
import { shareChangeOf } from './shareChangeResult'
import { ScheduleProposalCard } from '../schedule-proposals/ScheduleProposalCard'
import type { ScheduleProposalsClient } from '../schedule-proposals/api'
import { SettingsChangeCard } from '../settings-changes/SettingsChangeCard'
import type { SettingsChangesClient } from '../settings-changes/api'
import type { ConversationalAgentsClient } from '../conversational-agents/api'
import { settingsChangeIdsOf, settingsChangeOf, withdrawnChangeOf } from './settingsChangeResult'
import { WithdrawnChangeSync } from '../settings-changes/WithdrawnChangeSync'
import { SecretOfferCard } from '../settings-changes/SecretOfferCard'
import { secretCardOf } from '../settings-changes/secretCardResult'
import { SetupChoices } from './SetupChoices'
import { setupChoicesOf } from './setupAnswers'
import type { ChatConnectionsClient } from '../chat-connections/api'
import { ConnectionOfferCard } from '../chat-connections/ConnectionOfferCard'
import type { PackageAccessClient } from '../package-access/api'
import { PackageAccessOfferCard } from '../package-access/PackageAccessOfferCard'
import {
  allQueryAccessOffers,
  packageAccessCardOf,
} from '../package-access/packageAccessCardResult'
import { QueryAccessOfferCard } from '../package-access/QueryAccessOfferCard'
import { NotConnectedCards } from '../chat-connections/NotConnectedCards'
import { connectionCardOf } from '../chat-connections/connectionCardResult'
import type { WorkflowRunCardClient } from '../workflow-run-card/api'
import { WorkflowRunCard } from '../workflow-run-card/RunCard'
import { runCardOf } from '../workflow-run-card/runCardResult'
import type { ArtifactsApi } from './artifactsApi'
import { DecisionView, type DecisionHandlers } from './DecisionView'
import type { ChatMessage, DecisionCard } from './model'
import { AnswerDataTable } from './AnswerDataTable'
import { DocumentResults, documentSearchText, searchAgainMessage } from './DocumentResults'
import { withDocumentSearch } from './documentSearch'
import type { DocumentPreview } from './documentPreview'
import { chosenFilesContext, type FoundDocument } from './foundDocuments'
import { referToRow } from './genui/viewState'
import { notConnectedTarget, tableMarkdown } from './toolText'
import { ANSWER_COMPONENTS } from './AnswerLink'
import { answerExtras, settledExtras, type AnswerExtra } from './answerTables'
import { withoutCurrency } from './keyNumber'
import { KeyNumberCard } from './KeyNumberCard'
import { PIN_COPY, pinCandidates, tileTitle } from './pinHome'
import { usePinAnswer } from './usePinAnswer'
import { nextActionsOf } from './nextActions'
import { resolveBlanks } from './placeholders'
import { messageText, resultSegments, segmentsOf } from './segments'
import { StepRun } from './StepRun'
import { TimedOutApprovalCard } from './TimedOutApprovalCard'
import { ASK_AGAIN_WAITS, timedOutFromHistory, timedOutTitle } from './timedOutApproval'
import { stripTrailerFences } from './trailerFences'
import { heldKeys, liveStatus, updateKeys } from './textingStyle'
import { TextBubble } from './TextBubble'
import { bubbleTarget, useBubbleActions } from './bubbleActions'
import { ReactableBubble } from './ReactableBubble'
import { ViewHostProvider, type ViewHost } from './genui/viewContextProvider'
import { answerPieces, viewShowsFigures } from './genui/fence'

const COLLAPSE_AFTER_PX = 2500
const OLDER_COLLAPSE_AFTER_PX = 1200
const NOTHING_HELD: ReadonlySet<string> = new Set()

export interface AssistantIdentity {
  seed: string
  isDefault: boolean
  name: string
}

export interface ArtifactCards {
  artifacts: ArtifactsApi
  origin: string
}

export interface Suggest {
  disabled: boolean
  disabledReason?: string
  onPick: (text: string, turnId: string | null) => void
  onSend?: (text: string) => void
  onCardSend?: (text: string) => void
  onResend?: (text: string) => void
  onSendAction?: (text: string, turnId: string | null) => void
  onFocus?: () => void
}

export interface ViewAsk {
  send: (text: string) => void
  focus: () => void
  blockedReason?: string
}

const QUESTION_TOOL = /(^|__)AskUserQuestion$/

export const AssistantMessage = ({
  message,
  identity,
  latest = false,
  failed = false,
  onFeedback,
  question,
  asked: askedText = '',
  replyAfter = '',
  decisions,
  decisionHandlers,
  suggest,
  setupSuggest,
  artifactCards,
  scheduleProposals,
  settingsChanges,
  conversationalAgents,
  chatConnections,
  workflowRunCards,
  readPrivateDocumentQuery,
  packageAccess,
  chatId,
  fileChips,
  citations,
  documentPreview,
  paneErrored,
  onOpenApp,
  pinToHome,
  onRunDetails,
  onBadAnswer,
  canFix = false,
  onContinueTopic,
  resultOnly = false,
  viewAsk,
  exchangeAt,
}: {
  message: ChatMessage
  identity: AssistantIdentity
  latest?: boolean
  failed?: boolean
  onFeedback: SendFeedback
  question: string
  asked?: string
  replyAfter?: string
  decisions: Readonly<Record<string, DecisionCard>>
  decisionHandlers: DecisionHandlers
  suggest: Suggest | undefined
  setupSuggest?: Suggest | undefined
  artifactCards: ArtifactCards | undefined
  scheduleProposals?: ScheduleProposalsClient
  settingsChanges?: SettingsChangesClient
  conversationalAgents?: ConversationalAgentsClient
  chatConnections?: ChatConnectionsClient
  workflowRunCards?: WorkflowRunCardClient
  readPrivateDocumentQuery?: ReadPrivateDocumentQuery
  packageAccess?: PackageAccessClient
  chatId?: string
  fileChips: FileChipsContext | undefined
  citations: Citations | undefined
  documentPreview?: DocumentPreview
  paneErrored: ReadonlySet<string>
  onOpenApp?: OpenDataApp
  pinToHome: PinToHome | undefined
  onRunDetails?: () => void
  onBadAnswer?: SendBadAnswer
  canFix?: boolean
  onContinueTopic?: () => void
  resultOnly?: boolean
  viewAsk?: ViewAsk
  exchangeAt?: (toolUseId: string) => ReactNode
}) => {
  const next = useLookNext()
  const body = useRef<HTMLDivElement>(null)
  const [bodyEmpty, setBodyEmpty] = useState(false)
  useLayoutEffect(() => {
    setBodyEmpty(body.current?.childElementCount === 0)
  }, [message, decisions, paneErrored, fileChips])
  const live = message.streaming === true
  const arrivedLive = live || message.arrivedLive === true
  const viewSend = viewAsk?.send
  const viewFocus = viewAsk?.focus
  const viewBlocked = live ? 'Wait for Agnes to finish this answer' : viewAsk?.blockedReason
  const viewHost = useMemo<ViewHost>(
    () => ({
      chatId: chatId ?? null,
      messageId: message.id,
      onAsk: viewSend,
      onFocusComposer: viewFocus,
      askBlockedReason: viewBlocked,
      replied: replyAfter,
    }),
    [chatId, message.id, viewSend, viewFocus, viewBlocked, replyAfter],
  )
  const provenance = live ? null : <AnswerProvenance message={message} citations={citations} />
  const all = segmentsOf(message.parts)
  const segments = resultOnly ? resultSegments(all) : all
  const extras = useMemo(() => {
    if (!next || message.id.startsWith('local-')) return new Map<string, AnswerExtra[]>()
    const parsed = segmentsOf(message.parts)
    if (live) return settledExtras(parsed)
    const stepSegments = parsed.flatMap((segment) => (segment.kind === 'steps' ? [segment] : []))
    return withDocumentSearch(
      answerExtras(stepSegments, messageText(message.parts)),
      stepSegments,
      true,
    )
  }, [next, live, message.id, message.parts])
  const exchangeOnly = (segment: (typeof segments)[number]) =>
    segment.kind === 'steps' && segment.parts.every(isMessageCall)
  const updates = updateKeys(segments.filter((segment) => !exchangeOnly(segment)))
  const progressSteps = segments.reduce(
    (last, segment, index) => (segment.kind === 'steps' && !exchangeOnly(segment) ? index : last),
    -1,
  )
  const firstDecision = segments.findIndex((segment) => segment.kind === 'decision')
  const progressEnd = firstDecision === -1 ? progressSteps : Math.min(progressSteps, firstDecision)
  const held = live ? heldKeys(segments) : NOTHING_HELD
  const steps = segments.flatMap((segment) => (segment.kind === 'steps' ? segment.parts : []))
  const settledCards = segments.flatMap((segment) => {
    const card = segment.kind === 'decision' ? decisions[segment.requestId] : undefined
    return card && card.decision !== null ? [card] : []
  })
  const recorded = new Set(
    settledCards.flatMap((card) =>
      card.kind === 'approval' &&
      card.toolUseId &&
      card.decision !== 'allow' &&
      card.decision !== 'allow_session'
        ? [card.toolUseId]
        : [],
    ),
  )
  const asked = settledCards.some((card) => card.kind === 'question')
  const processSteps = steps.filter(
    (part) =>
      !recorded.has(part.tool_use_id) &&
      !(asked && QUESTION_TOOL.test(part.tool)) &&
      !(!live && part.state === 'output-error' && notConnectedTarget(part.result) !== null),
  )
  const recovered = segments.every(
    (segment, index) =>
      segment.kind !== 'steps' ||
      !segment.parts.some((part) => part.state === 'output-error') ||
      segments.slice(index + 1).some((later) => later.kind === 'text'),
  )
  const shows = answerShows(message, segments, decisions, paneErrored)
  const timedOut = !live
    ? timedOutFromHistory(message.parts, decisions, decisionHandlers.brand)
    : []
  const actions = suggest ? nextActionsOf(messageText(message.parts)) : []
  const chipFiles =
    fileChips && !live ? chipFilesOf(message.files, fileChips.delivered[message.id]) : []
  const claims = live ? [] : (message.sources?.claims ?? [])
  const apps = next && !live ? dataAppsOf(message.parts) : []
  const card = cardOf(message)
  const viewed = card !== null && viewShowsFigures(messageText(message.parts))
  const cardSegment = card
    ? segments.reduce((last, segment, index) => (segment.kind === 'text' ? index : last), -1)
    : -1
  const pinCandidate =
    pinToHome && !live
      ? lastPinCandidate(
          message.parts.filter((part) => part.type === 'tool'),
          question,
        )
      : null
  const bubbles = useBubbleActions()
  const { pinned, pinNow } = usePinAnswer()
  const keyNumberSql = [...extras.values()]
    .flat()
    .flatMap((extra) =>
      extra.kind === 'number' ? pinCandidates([extra.part], question).map((c) => c.sql) : [],
    )
  const answerPin =
    pinToHome && pinCandidate && !keyNumberSql.includes(pinCandidate.sql)
      ? { candidate: pinCandidate, pin: pinToHome }
      : null
  const answerItems: OverflowMenuItem[] =
    live || failed
      ? []
      : [
          ...(onContinueTopic
            ? [
                {
                  label: 'Continue from here (new topic)',
                  icon: <MessageSquarePlus />,
                  onSelect: onContinueTopic,
                },
              ]
            : []),
          ...(answerPin
            ? [
                {
                  label: pinned ? PIN_COPY.pinned : PIN_COPY.label,
                  icon: <Pin />,
                  onSelect: () => pinNow(answerPin),
                },
              ]
            : []),
          ...(message.producerRunId && onRunDetails
            ? [{ label: 'Run details', icon: <Info />, onSelect: onRunDetails }]
            : []),
        ]
  const copyText = live
    ? ''
    : segments
        .flatMap((segment) => {
          if (segment.kind === 'text')
            return updates.has(segment.key) ? [] : [stripTrailerFences(segment.text).trim()]
          if (segment.kind !== 'steps') return []
          return (extras.get(segment.key) ?? []).map((extra) =>
            extra.kind === 'documents'
              ? documentSearchText(extra.search)
              : extra.kind === 'table'
                ? tableMarkdown(extra.table.columns, extra.table.rows)
                : `${formatNumber(extra.value)} ${tileTitle(extra.column, question).toLowerCase()}${extra.labels.length > 0 ? `, ${extra.labels.join(', ')}` : ''} (${extra.source.toLowerCase()})`,
          )
        })
        .filter(Boolean)
        .join('\n\n')
  const setupHandler = setupSuggest
  const setup = setupHandler && !live ? setupChoicesOf(messageText(message.parts)) : []
  const cantHelp = decisionHandlers.quickChoices && !live ? message.sources?.cant_help : undefined
  const suggestions =
    suggest && cantHelp && actions.length > 0 ? (
      <CantHelpCard
        reason={cantHelp.reason}
        actions={actions}
        disabled={suggest.disabled}
        onPick={(text) =>
          suggest.onSendAction
            ? suggest.onSendAction(text, message.turnId ?? null)
            : suggest.onPick(text, message.turnId ?? null)
        }
      />
    ) : setupHandler && setup.length > 0 ? (
      <SetupChoices
        choices={setup}
        disabled={setupHandler.disabled}
        focus={latest}
        onPick={(text) =>
          setupHandler.onSend
            ? setupHandler.onSend(text)
            : setupHandler.onPick(text, message.turnId ?? null)
        }
      />
    ) : suggest && actions.length > 0 && !live ? (
      <ChatSuggestions
        items={actions}
        disabled={suggest.disabled}
        onPick={(text) =>
          suggest.onSendAction && !resolveBlanks(text)
            ? suggest.onSendAction(text, message.turnId ?? null)
            : suggest.onPick(text, message.turnId ?? null)
        }
        onEdit={
          suggest.onSendAction ? (text) => suggest.onPick(text, message.turnId ?? null) : undefined
        }
      />
    ) : null
  const processAt = segments.findIndex(
    (segment) =>
      segment.kind === 'steps' &&
      segment.parts.some((part) =>
        processSteps.some((step) => step.tool_use_id === part.tool_use_id),
      ),
  )
  const askAboutFiles = viewFocus
    ? (chosen: readonly FoundDocument[]) => {
        referToRow(chatId ?? null, chosenFilesContext(chosen))
        viewFocus()
      }
    : undefined
  const documentErrorShown = [...extras.values()]
    .flat()
    .some(
      (extra) =>
        extra.kind === 'documents' &&
        (extra.search.outcome?.kind === 'failed' || extra.search.outcome?.kind === 'partial'),
    )
  const processBlock = (
    <>
      {processSteps.length > 0 && !message.id.startsWith('local-') && (
        <StepRun
          parts={processSteps}
          live={live}
          recovered={recovered}
          failed={failed}
          quietDocumentErrors={documentErrorShown}
          chatId={chatId}
          asker={identity}
          latest={latest}
        />
      )}
    </>
  )
  const connectAt = live
    ? -1
    : segments.findIndex(
        (segment) =>
          segment.kind === 'steps' &&
          segment.parts.some((part) => notConnectedTarget(part.result) !== null),
      )
  const connectBlock = (
    <NotConnectedCards parts={steps} sessionId={chatId} client={chatConnections} />
  )
  const proseTargets = (text: string) => {
    const pieces = answerPieces(linkBulletSources(linkArtifactIds(text, claims), []).markdown)
    const rawPieces = answerPieces(text)
    return pieces.map((piece, at) => {
      const raw = rawPieces.length === pieces.length ? rawPieces[at] : undefined
      return piece.kind !== 'view' && raw?.kind === 'prose'
        ? bubbleTarget(message.turnId, raw.text, piece.text)
        : null
    })
  }
  const menuBubble = (() => {
    if (!bubbles || answerItems.length === 0 || message.id.startsWith('local-')) return null
    for (let index = segments.length - 1; index >= 0; index -= 1) {
      const segment = segments[index]
      if (segment?.kind !== 'text' || held.has(segment.key)) continue
      if (updates.has(segment.key)) {
        if (bubbleTarget(message.turnId, segment.text)) return segment.key
        continue
      }
      if (card && index === cardSegment) {
        const cardTargets = cardBubbleTargets(card, segment.text, claims, message.turnId, (raw) =>
          linkArtifactIds(raw, claims),
        )
        if (cardTargets.menuAt !== null) return 'card'
        continue
      }
      const targets = proseTargets(segment.text)
      for (let at = targets.length - 1; at >= 0; at -= 1) {
        if (targets[at]) return `${segment.key}:${at}`
      }
    }
    return null
  })()
  const segmentView = (segment: (typeof segments)[number], index: number) => {
    if (segment.kind === 'decision') {
      const card = decisions[segment.requestId]
      if (card?.kind === 'approval' && card.decision === 'timeout')
        return (
          <TimedOutApprovalCard
            key={segment.key}
            title={timedOutTitle(card, decisionHandlers.brand)}
            onSend={suggest?.onCardSend}
            disabled={suggest?.disabled || live}
            disabledReason={suggest?.disabled ? suggest.disabledReason : ASK_AGAIN_WAITS}
          />
        )
      return card && card.decision !== null ? (
        <DecisionView key={segment.key} card={card} handlers={decisionHandlers} />
      ) : null
    }
    if (segment.kind === 'steps') {
      const shown = extras.get(segment.key)
      const rows = index >= progressEnd ? exchanges[index] : undefined
      if (!shown) return rows?.length ? <Fragment key={segment.key}>{rows}</Fragment> : null
      return (
        <Fragment key={segment.key}>
          {rows}
          {shown.map((extra) => {
            if (extra.kind === 'documents')
              return (
                <DocumentResults
                  key={extra.key}
                  search={extra.search}
                  onAskAbout={askAboutFiles}
                  onRetry={
                    suggest?.onResend
                      ? () => suggest.onResend?.(searchAgainMessage(askedText))
                      : undefined
                  }
                  retryDisabledReason={
                    suggest?.disabled ? (suggest.disabledReason ?? ASK_AGAIN_WAITS) : undefined
                  }
                  onPreview={documentPreview?.open}
                  previewing={documentPreview?.current ?? null}
                  anchor={`${message.id}/${extra.key}`}
                />
              )
            if (extra.kind === 'table')
              return (
                <AnswerDataTable
                  key={extra.key}
                  table={extra.table}
                  name={extra.name}
                  title={extra.title}
                />
              )
            const candidate = pinToHome ? pinCandidates([extra.part], question)[0] : undefined
            return (
              <KeyNumberCard
                key={extra.key}
                value={extra.value}
                column={extra.column}
                labels={extra.labels}
                title={tileTitle(withoutCurrency(extra.column), question)}
                source={extra.source}
                pin={pinToHome && candidate ? { candidate, pin: pinToHome } : undefined}
              />
            )
          })}
        </Fragment>
      )
    }
    if (held.has(segment.key)) return null
    if (card && index === cardSegment) {
      return (
        <ViewHostProvider key={segment.key} host={viewHost}>
          <AnswerCardBody
            card={card}
            text={segment.text}
            linkText={(raw) => linkArtifactIds(raw, claims)}
            chooser={identity.name}
            claims={claims}
            citations={citations}
            anchor={message.id}
            tile={!viewed}
            extra={menuBubble === 'card' ? answerItems : undefined}
            turnId={message.id.startsWith('local-') ? undefined : message.turnId}
          />
        </ViewHostProvider>
      )
    }
    const markdown = linkBulletSources(
      live ? segment.text : linkArtifactIds(segment.text, claims),
      [],
    ).markdown
    const streaming = live && index === segments.length - 1
    const pieces = answerPieces(markdown)
    const rawPieces = answerPieces(segment.text)
    const reactable = !message.id.startsWith('local-')
    return (
      <ViewHostProvider key={segment.key} host={viewHost}>
        <div data-answer-text className="tw:flex tw:flex-col tw:gap-3">
          {pieces.map((piece, at) => {
            const body = (
              <AnswerMarkdown
                text={piece.text}
                streaming={streaming && at === pieces.length - 1}
                rawSvg
                components={ANSWER_COMPONENTS}
              />
            )
            const settled = reactable && !(streaming && at === pieces.length - 1)
            const raw = rawPieces.length === pieces.length ? rawPieces[at] : undefined
            return piece.kind === 'view' ? (
              <div key={at}>{body}</div>
            ) : (
              <ReactableBubble
                key={at}
                extra={menuBubble === `${segment.key}:${at}` ? answerItems : undefined}
                target={
                  settled && raw?.kind === 'prose'
                    ? bubbleTarget(message.turnId, raw.text, piece.text)
                    : null
                }
              >
                <TextBubble>{body}</TextBubble>
              </ReactableBubble>
            )
          })}
        </div>
      </ViewHostProvider>
    )
  }
  const status = live ? liveStatus(processSteps, held.size > 0) : null
  const exchanges = exchangeAt
    ? segments.map((segment) =>
        segment.kind === 'steps'
          ? segment.parts.flatMap((part) => {
              const row = exchangeAt(part.tool_use_id)
              return row ? [<Fragment key={`exchange-${part.tool_use_id}`}>{row}</Fragment>] : []
            })
          : [],
      )
    : []
  if (!shows && apps.length === 0 && !exchanges.some((rows) => rows.length > 0)) return null
  return (
    <ChatAnswerFrame latest={latest} after={suggestions}>
      {segments.map((segment, index) =>
        segment.kind === 'steps' ? (
          index < progressEnd ? (
            exchanges[index]
          ) : null
        ) : segment.kind === 'text' && updates.has(segment.key) ? (
          <MessageBubble key={`update-${segment.key}`} variant="assistant">
            <ReactableBubble
              extra={menuBubble === segment.key ? answerItems : undefined}
              target={
                message.id.startsWith('local-') ? null : bubbleTarget(message.turnId, segment.text)
              }
            >
              <TextBubble>
                <div data-answer-text data-answer-update>
                  <AnswerMarkdown
                    text={segment.text}
                    streaming={false}
                    components={ANSWER_COMPONENTS}
                  />
                </div>
              </TextBubble>
            </ReactableBubble>
          </MessageBubble>
        ) : null,
      )}
      <div hidden={bodyEmpty}>
        <MessageBubble
          variant="assistant"
          createdAt={message.createdAt}
          collapseAfterPx={
            next
              ? live || latest
                ? Number.POSITIVE_INFINITY
                : OLDER_COLLAPSE_AFTER_PX
              : live
                ? undefined
                : COLLAPSE_AFTER_PX
          }
          footer={provenance && next ? provenance : undefined}
          actions={
            live ||
            failed ||
            message.id.startsWith('local-') ||
            (bubbles
              ? !(onBadAnswer && message.turnId && bubbles.downTurn === message.turnId) &&
                (menuBubble !== null || answerItems.length === 0)
              : !copyText &&
                segments.every((segment) => segment.kind === 'steps') &&
                apps.length === 0 &&
                chipFiles.length === 0 &&
                !card &&
                !message.producerRunId) ? undefined : (
              <AnswerFooter
                copyText={copyText}
                question={question}
                turnId={message.turnId}
                onFeedback={onFeedback}
                answerItems={menuBubble === null ? answerItems : []}
                onBadAnswer={onBadAnswer}
                canFix={canFix}
                focusComposer={decisionHandlers.focusComposer}
              />
            )
          }
        >
          <div ref={body} className="tw:flex tw:flex-col tw:gap-3">
            {processAt <= 0 && processBlock}
            {segments.map((segment, index) => (
              <Fragment key={`at-${segment.key}`}>
                {index === processAt && index > 0 && processBlock}
                {updates.has(segment.key) ? null : segmentView(segment, index)}
                {index === connectAt && connectBlock}
              </Fragment>
            ))}
            {timedOut.map((approval) => (
              <TimedOutApprovalCard
                key={approval.key}
                title={approval.title}
                onSend={suggest?.onCardSend}
                disabled={suggest?.disabled}
                disabledReason={suggest?.disabledReason}
              />
            ))}
            {artifactCards &&
              steps.flatMap((part) => {
                const artifact = artifactResultOf(part, artifactCards.origin)
                return artifact
                  ? [
                      <ArtifactCard
                        key={part.tool_use_id}
                        artifact={artifact}
                        artifacts={artifactCards.artifacts}
                        undoable={message.persistedId === undefined}
                      />,
                    ]
                  : []
              })}
            {artifactCards &&
              steps.flatMap((part) => {
                const change = shareChangeOf(part)
                return change
                  ? [
                      <ShareChangeCard
                        key={part.tool_use_id}
                        change={change}
                        artifacts={artifactCards.artifacts}
                      />,
                    ]
                  : []
              })}
            {steps.flatMap((part) => {
              const agent = createdAgentOf(part)
              return agent
                ? [
                    <CreatedAgentLink
                      key={part.tool_use_id}
                      agent={agent}
                      client={conversationalAgents}
                      madeAt={message.createdAt}
                      live={arrivedLive}
                    />,
                  ]
                : []
            })}
            {chatConnections &&
              steps.flatMap((part) => {
                const card = connectionCardOf(part)
                return card
                  ? [
                      <ConnectionOfferCard
                        key={part.tool_use_id}
                        card={card}
                        client={chatConnections}
                      />,
                    ]
                  : []
              })}
            {packageAccess &&
              steps.flatMap((part) => {
                const card = packageAccessCardOf(part)
                return card
                  ? [
                      <PackageAccessOfferCard
                        key={part.tool_use_id}
                        card={card}
                        client={packageAccess}
                      />,
                    ]
                  : []
              })}
            {chatId && readPrivateDocumentQuery && (
              <PrivateDocumentAnswers
                chatId={chatId}
                parts={steps}
                read={readPrivateDocumentQuery}
                question={question}
              />
            )}
            {packageAccess &&
              allQueryAccessOffers(steps).map(({ key, offer }) => (
                <QueryAccessOfferCard key={key} offer={offer} client={packageAccess} />
              ))}
            {workflowRunCards &&
              steps.flatMap((part) => {
                const card = runCardOf(part)
                return card
                  ? [
                      <WorkflowRunCard
                        key={part.tool_use_id}
                        card={card}
                        client={workflowRunCards}
                      />,
                    ]
                  : []
              })}
            {scheduleProposals &&
              steps.flatMap((part) => {
                const proposal = scheduleProposalOf(part)
                return proposal
                  ? [
                      <ScheduleProposalCard
                        key={part.tool_use_id}
                        client={scheduleProposals}
                        proposalId={proposal.id}
                        confirmUrl={proposal.confirmUrl}
                      />,
                    ]
                  : []
              })}
            {settingsChanges &&
              steps.flatMap((part) => {
                const card = secretCardOf(part)
                return card
                  ? [
                      <SecretOfferCard
                        key={part.tool_use_id}
                        card={card}
                        client={settingsChanges}
                      />,
                    ]
                  : []
              })}
            {settingsChanges &&
              !live &&
              settingsChangeIdsOf(messageText(message.parts)).map((changeId) => (
                <SettingsChangeCard key={changeId} client={settingsChanges} changeId={changeId} />
              ))}
            {settingsChanges &&
              steps.flatMap((part) => {
                const changeId = settingsChangeOf(part)
                return changeId
                  ? [
                      <SettingsChangeCard
                        key={part.tool_use_id}
                        client={settingsChanges}
                        changeId={changeId}
                        live={arrivedLive}
                      />,
                    ]
                  : []
              })}
            {settingsChanges &&
              steps.flatMap((part) => {
                const changeId = withdrawnChangeOf(part)
                return changeId
                  ? [<WithdrawnChangeSync key={part.tool_use_id} changeId={changeId} />]
                  : []
              })}
            {fileChips && chipFiles.length > 0 && (
              <FileChips files={chipFiles} context={fileChips} />
            )}
            {apps.length > 0 && <DataAppRows apps={apps} onOpen={onOpenApp} />}
            {!live && (
              <DataAppNotes parts={message.parts} paneErrored={paneErrored} credentials={!next} />
            )}
            {!next && provenance}
            {decisionHandlers.memory &&
              !live &&
              notesOf(message).map((note) => (
                <UserNoteLine key={note.id} note={note} client={decisionHandlers.client} />
              ))}
            {message.agentQuestion && (
              <AgentQuestionCard
                question={message.agentQuestion}
                client={decisionHandlers.client}
                identity={identity}
              />
            )}
          </div>
        </MessageBubble>
      </div>
      {status && <ChatThinking label={status.label} moment={status.moment} />}
    </ChatAnswerFrame>
  )
}
