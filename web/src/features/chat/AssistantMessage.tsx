import { MessageBubble } from '@keboola/design'
import { ChatAnswerFrame, ChatProcess, ChatSuggestions } from '../../patterns'
import { AgentQuestionCard } from './AgentQuestionCard'
import { notesOf } from './userNotes'
import { UserNoteLine } from './UserNoteLine'
import { AnswerFooter, type SendFeedback } from './AnswerFooter'
import { AnswerProvenance } from './AnswerProvenance'
import type { Citations } from './citation'
import { DataAppNotes } from './DataAppNotes'
import { linkArtifactIds } from './sources'
import { AnswerMarkdown } from './AnswerMarkdown'
import { ArtifactCard } from './ArtifactCard'
import { chipFilesOf, FileChips, type FileChipsContext } from './FileChips'
import { artifactResultOf } from './artifactResult'
import type { ArtifactsApi } from './artifactsApi'
import { DecisionView, type DecisionHandlers } from './DecisionView'
import type { ChatMessage, DecisionCard } from './model'
import { nextActionsOf } from './nextActions'
import { messageText, segmentsOf } from './segments'
import { StepRun } from './StepRun'
import { stripTrailerFences } from './trailerFences'

const COLLAPSE_AFTER_PX = 2500

export interface AssistantIdentity {
  seed: string
  isDefault: boolean
}

export interface ArtifactCards {
  artifacts: ArtifactsApi
  origin: string
}

export interface Suggest {
  disabled: boolean
  onPick: (text: string, turnId: string | null) => void
}

export const AssistantMessage = ({
  message,
  latest = false,
  failed = false,
  onFeedback,
  onAskAgain,
  question,
  decisions,
  decisionHandlers,
  suggest,
  artifactCards,
  fileChips,
  citations,
  paneErrored,
}: {
  message: ChatMessage
  identity: AssistantIdentity
  latest?: boolean
  failed?: boolean
  onFeedback: SendFeedback
  onAskAgain: (() => void) | undefined
  question: string
  decisions: Readonly<Record<string, DecisionCard>>
  decisionHandlers: DecisionHandlers
  suggest: Suggest | undefined
  artifactCards: ArtifactCards | undefined
  fileChips: FileChipsContext | undefined
  citations: Citations | undefined
  paneErrored: ReadonlySet<string>
}) => {
  const live = message.streaming === true
  const segments = segmentsOf(message.parts)
  const steps = segments.flatMap((segment) => (segment.kind === 'steps' ? segment.parts : []))
  const recovered = segments.every(
    (segment, index) =>
      segment.kind !== 'steps' ||
      !segment.parts.some((part) => part.state === 'output-error') ||
      segments.slice(index + 1).some((later) => later.kind === 'text'),
  )
  const shows =
    live ||
    steps.length > 0 ||
    segments.some(
      (segment) =>
        segment.kind === 'text' ||
        (segment.kind === 'decision' && decisions[segment.requestId]?.decision != null),
    ) ||
    (message.files?.length ?? 0) > 0 ||
    message.agentQuestion !== undefined
  const actions = suggest ? nextActionsOf(messageText(message.parts)) : []
  const chipFiles =
    fileChips && !live ? chipFilesOf(message.files, fileChips.delivered[message.id]) : []
  const claims = live ? [] : (message.sources?.claims ?? [])
  const copyText = live ? '' : stripTrailerFences(messageText(message.parts)).trim()
  const suggestions =
    suggest && actions.length > 0 ? (
      <ChatSuggestions
        items={actions}
        disabled={suggest.disabled || live}
        onPick={(text) => suggest.onPick(text, message.turnId ?? null)}
      />
    ) : null
  if (!shows) return null
  return (
    <ChatAnswerFrame latest={latest} after={suggestions}>
      <MessageBubble
        variant="assistant"
        createdAt={message.createdAt}
        collapseAfterPx={live ? undefined : COLLAPSE_AFTER_PX}
        actions={
          live || failed || message.id.startsWith('local-') ? undefined : (
            <AnswerFooter
              createdAt={message.createdAt}
              copyText={copyText}
              question={question}
              turnId={message.turnId}
              onFeedback={onFeedback}
              onAskAgain={onAskAgain}
            />
          )
        }
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          {steps.length > 0 && (
            <ChatProcess>
              <StepRun parts={steps} live={live} recovered={recovered} />
            </ChatProcess>
          )}
          {segments.map((segment, index) => {
            if (segment.kind === 'decision') {
              const card = decisions[segment.requestId]
              return card && card.decision !== null ? (
                <DecisionView key={segment.key} card={card} handlers={decisionHandlers} />
              ) : null
            }
            if (segment.kind === 'steps') return null
            return (
              <AnswerMarkdown
                key={segment.key}
                text={live ? segment.text : linkArtifactIds(segment.text, claims)}
                streaming={live && index === segments.length - 1}
              />
            )
          })}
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
          {fileChips && chipFiles.length > 0 && <FileChips files={chipFiles} context={fileChips} />}
          {!live && <DataAppNotes parts={message.parts} paneErrored={paneErrored} />}
          {!live && <AnswerProvenance message={message} citations={citations} />}
          {decisionHandlers.memory &&
            !live &&
            notesOf(message).map((note) => (
              <UserNoteLine key={note.id} note={note} client={decisionHandlers.client} />
            ))}
          {message.agentQuestion && (
            <AgentQuestionCard question={message.agentQuestion} client={decisionHandlers.client} />
          )}
        </div>
      </MessageBubble>
    </ChatAnswerFrame>
  )
}
