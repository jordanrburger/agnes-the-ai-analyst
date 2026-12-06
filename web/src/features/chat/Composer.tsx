import { chatColumn, formatNumber, useLookNext, useNarrow } from '../../patterns'
import {
  Badge,
  Button,
  ContextChip,
  ModeChip,
  PROMPT_INPUT_CONTAINER,
  PromptInput,
} from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useEffect, useRef, type ReactNode, type RefObject } from 'react'
import type { ApiClient } from '../../api/client'
import { composerShellClass, composerShellStackedClass } from '../../patterns/Composer'
import { AiBeam } from '../../patterns/motion'
import { useToastClearance } from '../../patterns/toast'
import type { SessionRow } from './api'
import { overCapLabel } from './artifactPick'
import { ComposerAttachmentStrip } from './ComposerAttachmentStrip'
import { ComposerContextChips } from './ComposerContextChips'
import { markViewContextSent, usePendingView } from './genui/viewState'
import { ComposerDialogs } from './ComposerDialogs'
import type { MediaUpload } from './mediaAccept'
import { PAUSED_PLACEHOLDER } from './errorCopy'
import { mentionGroupHeading } from './mentions'
import { MEMORY_OFF_LABEL, MEMORY_OFF_TITLE, memoryHint } from './memory'
import { PlusMenu, type ConnectMode, type UploadAction } from './PlusMenu'
import type { ComposerAttachments } from './useComposerAttachments'
import type { ComposerContextState } from './useComposerContext'
import type { MemoryChoice } from './useMemoryChoice'
import { useMentions } from './useMentions'
import type { useSlashCommands } from './useSlashCommands'

export interface ComposerProps {
  value: string
  onValueChange: (value: string) => void
  onSend: (text: string) => void
  onStop: () => void
  onSteer?: (text: string) => boolean
  steeringPending?: boolean
  onFocus: () => void
  quietPreparation?: boolean
  preparationPending?: boolean
  onEscape: () => void
  textareaRef: RefObject<HTMLTextAreaElement | null>
  streaming: boolean
  working?: boolean
  busy: boolean
  readOnly: boolean
  paused: boolean
  waitingOn: 'approval' | 'question' | null
  history: string[]
  api: ApiClient
  brand: string
  chatId: string | null
  sessions: readonly SessionRow[]
  attachments: ComposerAttachments
  context: ComposerContextState
  codeAsk?: { label: string; onRemove: () => void } | null
  memory: MemoryChoice
  memoryNotes: number
  slash: ReturnType<typeof useSlashCommands>
  mediaUpload: MediaUpload | undefined
  maxChars?: number
  canArtifacts: boolean
  connect?: ConnectMode | null
  canMentionPeople: boolean
  canMentionAgents?: boolean
  selfAgentId?: string | null
  dragActive: boolean
  idlePlaceholder?: string | null
  call?: ReactNode
  approvals?: ReactNode
  model?: ReactNode
  dialog: UploadAction | null
  onDialogChange: (action: UploadAction | null) => void
  sendWhileAnswering?: boolean
  sendHeld?: boolean
  queued?: { text: string; label: string; artifacts?: number; onCancel: () => void } | null
  wide?: boolean
}

const placeholderFor = (
  readOnly: boolean,
  paused: boolean,
  waitingOn: ComposerProps['waitingOn'],
  idle: string | null | undefined,
) => {
  if (readOnly) return idle || 'This conversation is read-only'
  if (paused) return PAUSED_PLACEHOLDER
  if (waitingOn === 'question') return 'Pick an answer above…'
  if (waitingOn === 'approval') return 'Pick an option above…'
  return idle || 'Ask a question…'
}

const lengthOver = (text: string, max: number | undefined) =>
  max !== undefined && text.length > max && [...text].length > max

export const overLimitCopy = (length: number, max: number) =>
  `This message is ${formatNumber(length)} characters, over the ${formatNumber(max)} limit. ` +
  'Shorten it, or attach long text as a file instead.'

export const Composer = ({
  value,
  onValueChange,
  onSend,
  onStop,
  onSteer,
  steeringPending = false,
  onFocus,
  quietPreparation = false,
  preparationPending = false,
  onEscape,
  textareaRef,
  streaming,
  working = streaming,
  busy,
  readOnly,
  paused,
  waitingOn,
  history,
  api,
  brand,
  chatId,
  sessions,
  attachments,
  context,
  codeAsk = null,
  memory,
  memoryNotes,
  slash,
  mediaUpload,
  maxChars,
  canArtifacts,
  connect = null,
  canMentionPeople,
  canMentionAgents = false,
  selfAgentId = null,
  dragActive,
  idlePlaceholder,
  call,
  approvals,
  model,
  dialog,
  onDialogChange,
  sendWhileAnswering = false,
  sendHeld = false,
  queued = null,
  wide = false,
}: ComposerProps) => {
  const next = useLookNext()
  const touch = useNarrow('(hover: none) and (pointer: coarse)')
  const focusedWhileBusy = useRef(false)
  useEffect(() => {
    if (busy || !focusedWhileBusy.current) return
    focusedWhileBusy.current = false
    const box = textareaRef.current
    if (box && document.activeElement === box) box.blur()
  }, [busy, textareaRef])
  const shell = useRef<HTMLDivElement | null>(null)
  useToastClearance(shell)
  const mentions = useMentions(
    api,
    canMentionPeople,
    value,
    textareaRef,
    canMentionAgents,
    selfAgentId,
  )
  const queuedArtifacts = queued?.artifacts ?? 0
  const overCap = overCapLabel(attachments.artifacts.length, queuedArtifacts) !== ''
  const hasContext =
    context.selection !== null ||
    context.run !== null ||
    Boolean(context.reply) ||
    codeAsk !== null ||
    context.about?.about.kind === 'documents'
  const pendingView = usePendingView(chatId)
  const tooLong = lengthOver(value, maxChars)
  const hint =
    tooLong && maxChars !== undefined
      ? overLimitCopy([...value].length, maxChars)
      : memory.inPlay
        ? memoryHint(memory.off, memoryNotes)
        : ''
  const locked = readOnly || paused
  const steer =
    streaming && onSteer && !waitingOn ? (
      <Button
        variant="invisible"
        size="small"
        disabled={steeringPending || tooLong}
        disabledReason={
          tooLong
            ? hint
            : readOnly
              ? 'This conversation is read-only'
              : paused
                ? 'Resume the agent before updating its answer'
                : attachments.count > 0 || hasContext
                  ? 'Send attachments and selected context as a follow-up'
                  : !value.trim()
                    ? 'Write a change to the current answer first'
                    : undefined
        }
        title={
          steeringPending
            ? 'Waiting for the agent to confirm the update'
            : attachments.count > 0 || hasContext
              ? 'Send attachments and selected context as a follow-up'
              : !value.trim()
                ? 'Write a change to the current answer first'
                : 'Send this change to the current answer; Send queues a follow-up'
        }
        onClick={() => {
          if (onSteer(value)) onValueChange('')
        }}
      >
        Update current answer
      </Button>
    ) : null
  return (
    <div
      ref={shell}
      style={wide ? undefined : chatColumn}
      className={`${wide ? '' : 'chat-gutter tw:mx-auto tw:px-4 tw:pb-4 '}tw:w-full ${PROMPT_INPUT_CONTAINER}${dragActive ? ' tw:rounded-xl tw:ring-2 tw:ring-primary' : ''}`}
      onFocus={(event) => {
        if (event.target === (textareaRef.current as EventTarget | null))
          focusedWhileBusy.current = busy && touch
        slash.want()
        mentions.want()
        onFocus()
      }}
      onKeyDownCapture={(event) => {
        if (event.key === 'Escape') onEscape()
      }}
    >
      {queued && (
        <div className="composer-queued" aria-live="polite">
          <span className="composer-queued__label">{queued.label}</span>
          <span className="composer-queued__text" title={queued.text}>
            {queued.text}
          </span>
          <Button
            variant="invisible"
            size="icon-sm"
            aria-label="Cancel the queued message"
            title="Put it back in the box, unsent"
            onClick={() => {
              queued.onCancel()
              textareaRef.current?.focus()
            }}
          >
            <X />
          </Button>
        </div>
      )}
      <AiBeam
        active={working || (quietPreparation && preparationPending && !locked)}
        quiet={quietPreparation && preparationPending && !working}
        radius={26}
      >
        <PromptInput
          sendIcon={next ? 'arrow-up' : undefined}
          value={value}
          onValueChange={onValueChange}
          onSend={(text) => {
            if (
              (!text.trim() && attachments.count === 0) ||
              paused ||
              overCap ||
              sendHeld ||
              lengthOver(text, maxChars)
            )
              return
            onSend(text)
            onValueChange('')
          }}
          onAbort={onStop}
          variant="default"
          minRows={1}
          shellClassName={`${composerShellClass} ${composerShellStackedClass}`}
          textareaRef={textareaRef}
          status={streaming ? 'streaming' : 'ready'}
          busy={busy}
          allowSendWhileBusy={sendWhileAnswering}
          disabled={readOnly || paused}
          blurOnEscape
          canSubmitEmpty={attachments.count > 0}
          commands={slash.commands}
          commandsLoading={slash.loading}
          commandsEmptyText={slash.emptyText}
          slashTrigger="typed"
          mentions={mentions.commands}
          mentionInsert={(item) => `${item.value} `}
          mentionsGroupHeading={mentionGroupHeading}
          mentionsEmptyText={mentions.loading ? 'Loading…' : 'Nothing you can see matches'}
          disableSubmit={overCap || sendHeld || tooLong}
          onPasteFiles={sendHeld ? undefined : attachments.addFiles}
          suffix={
            <div className="composer-toolbar">
              <div className="composer-toolbar__start">
                <PlusMenu
                  artifacts={canArtifacts}
                  connection={connect}
                  disabled={locked || sendHeld}
                  mediaAccept={mediaUpload?.accept}
                  onFiles={attachments.addFiles}
                  onChoose={(action) => onDialogChange(action)}
                  memory={
                    memory.canToggle
                      ? { off: memory.off, disabled: locked, onToggle: memory.toggle }
                      : null
                  }
                />
                {memory.off &&
                  (memory.canToggle ? (
                    <ModeChip removeLabel={MEMORY_OFF_TITLE} onRemove={memory.toggle}>
                      {MEMORY_OFF_LABEL}
                    </ModeChip>
                  ) : (
                    <Badge color="gray-inverse">{MEMORY_OFF_LABEL}</Badge>
                  ))}
              </div>
              <PromptInput.Action>
                <div className="composer-toolbar__end">
                  {steer}
                  {approvals}
                  {!streaming && model}
                  {!streaming && call}
                </div>
              </PromptInput.Action>
            </div>
          }
          attachments={
            attachments.count > 0 || hasContext || pendingView ? (
              <div className="tw:flex tw:flex-col tw:gap-1">
                {pendingView && (
                  <ContextChip
                    label={pendingView.title}
                    excerpt={pendingView.state}
                    onRemove={() => markViewContextSent(chatId)}
                  />
                )}
                {hasContext && <ComposerContextChips context={context} />}
                {codeAsk && (
                  <ModeChip removeLabel="Remove the code reference" onRemove={codeAsk.onRemove}>
                    {`About: ${codeAsk.label}`}
                  </ModeChip>
                )}
                {attachments.count > 0 && (
                  <ComposerAttachmentStrip
                    attachments={attachments}
                    queuedArtifacts={queuedArtifacts}
                  />
                )}
              </div>
            ) : undefined
          }
          history={history}
          placeholder={placeholderFor(readOnly, paused, waitingOn, idlePlaceholder)}
          aria-label="Message"
          autoFocus={!touch}
        />
      </AiBeam>
      {hint && (
        <p
          aria-live="polite"
          className={`tw:mt-1 tw:px-1 tw:text-xs ${tooLong ? 'tw:text-destructive' : 'tw:text-muted-foreground'}`}
        >
          {hint}
        </p>
      )}
      <ComposerDialogs
        action={dialog}
        api={api}
        brand={brand}
        chatId={chatId}
        sessions={sessions}
        attachments={attachments}
        mediaUpload={mediaUpload}
        onClose={() => onDialogChange(null)}
      />
    </div>
  )
}
