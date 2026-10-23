import { MessageBubble } from '@keboola/design'
import { Fragment } from 'react'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { ChatAnswerWithAfter, ChatSuggestions } from '../../patterns'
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
  bare?: boolean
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
  identity,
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
  return (
    <ChatAnswerWithAfter after={suggestions} flush={identity.bare === true}>
      <MessageBubble
        variant="assistant"
        createdAt={message.createdAt}
        timestamp="visible"
        collapseAfterPx={live ? undefined : COLLAPSE_AFTER_PX}
        actions={
          live || message.id.startsWith('local-') ? undefined : (
            <AnswerFooter
              copyText={copyText}
              question={question}
              turnId={message.turnId}
              onFeedback={onFeedback}
              onAskAgain={onAskAgain}
            />
          )
        }
        avatar={
          identity.bare ? undefined : (
            <AgentAvatar
              seed={identity.seed}
              size={24}
              kind={identity.isDefault ? 'default' : 'named'}
              state={live ? 'responding' : 'idle'}
            />
          )
        }
      >
        <div className="tw:flex tw:flex-col tw:gap-3">
          {segments.map((segment, index) => {
            if (segment.kind === 'decision') {
              const card = decisions[segment.requestId]
              return card ? (
                <DecisionView key={segment.key} card={card} handlers={decisionHandlers} />
              ) : null
            }
            return segment.kind === 'steps' ? (
              <Fragment key={segment.key}>
                <StepRun
                  parts={segment.parts}
                  live={live}
                  recovered={segments.slice(index + 1).some((later) => later.kind === 'text')}
                />
                {artifactCards &&
                  segment.parts.flatMap((part) => {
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
              </Fragment>
            ) : (
              <AnswerMarkdown
                key={segment.key}
                text={live ? segment.text : linkArtifactIds(segment.text, claims)}
                streaming={live && index === segments.length - 1}
              />
            )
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
    </ChatAnswerWithAfter>
  )
}
