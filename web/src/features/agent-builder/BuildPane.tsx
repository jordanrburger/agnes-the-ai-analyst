import {
  AttachmentChip,
  Button,
  ChatNotice,
  MessageBubble,
  PromptInput,
  SuggestedPrompt,
  ThinkingIndicator,
  ToggleGroup,
  useFileDropTarget,
} from '@keboola/design'
import { Paperclip } from '@keboola/design/icons'
import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { KindTile, Note } from '../../patterns'
import { ProseBlock } from '../../patterns/ProseView'
import { ApprovalDecisionView } from '../chat/ApprovalDecisionView'
import { QuestionDecisionView } from '../chat/QuestionDecisionView'
import { attachMeta, attachPromise, CHAT_FILE_ACCEPT, IMAGE_ACCEPT } from './attachments'
import { DEFAULT_CHIPS, keptNote, openingMessage, patchFields, visibleStream } from './conversation'
import { phaseLabel } from './engineCopy'
import type { BuilderAgent, PageContext } from './model'
import { TurnCard } from './TurnCard'
import { useBuildConversation, type BuildConversation } from './useBuildConversation'
import type { AgentPatch } from './conversation'

export interface BuildPaneProps {
  api: ApiClient
  agent: BuilderAgent
  isNew: boolean
  readOnly: boolean
  context: PageContext
  templateId?: string
  save: () => Promise<BuilderAgent | null>
  apply: (writes: AgentPatch) => void
}

const ASSISTANT = 'The assistant'

function About() {
  return (
    <div className="tw:flex tw:items-start tw:gap-3">
      <KindTile kind="agent" size={32} />
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        An <strong>agent</strong> is a focused assistant built from your own stack — what it knows,
        what it can do, and where your team reaches it. It runs on your permissions, never anyone
        else’s.
      </p>
    </div>
  )
}

function Assistant({ text, note }: { text: string; note?: string }) {
  return (
    <>
      <MessageBubble variant="assistant">
        <ProseBlock source={text} />
      </MessageBubble>
      {note && <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{note}</p>}
    </>
  )
}

function Owner({ text }: { text: string }) {
  return (
    <MessageBubble variant="user">
      <span className="tw:whitespace-pre-wrap">{text}</span>
    </MessageBubble>
  )
}

function TemplateScheduleChoice({ conv }: { conv: BuildConversation }) {
  const schedule = conv.templateSchedule
  if (!schedule) return null
  return (
    <Note tone="neutral">
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <span>
          Suggested: <strong>{schedule.words}</strong>
        </span>
        <ToggleGroup
          type="single"
          size="small"
          aria-label="Suggested schedule"
          value={schedule.keep ? 'keep' : 'remove'}
          onValueChange={(value: string) => value && conv.keepTemplateSchedule(value === 'keep')}
        >
          <ToggleGroup.Item value="keep">Keep</ToggleGroup.Item>
          <ToggleGroup.Item value="remove">Remove</ToggleGroup.Item>
        </ToggleGroup>
      </span>
      <span className="tw:block tw:text-xs tw:text-muted-foreground">
        {schedule.keep
          ? 'It’s added when you save the draft.'
          : 'It won’t be added. You can add schedules after you save.'}
      </span>
    </Note>
  )
}

function Cards({ conv }: { conv: BuildConversation }) {
  const { question, approval } = conv.engine
  return (
    <>
      {question?.refusal && <ChatNotice tone="error">{question.refusal}</ChatNotice>}
      {question && (
        <QuestionDecisionView
          card={question}
          brand={ASSISTANT}
          onAnswer={(answers) => conv.answer(question.requestId, answers)}
          onDismiss={() => conv.answer(question.requestId, null)}
        />
      )}
      {approval && (
        <ApprovalDecisionView
          card={approval}
          brand={ASSISTANT}
          onDecide={(decision) => conv.decide(approval.requestId, decision)}
        />
      )}
    </>
  )
}

function Transcript({ conv, agent }: { conv: BuildConversation; agent: BuilderAgent }) {
  const ref = useRef<HTMLDivElement | null>(null)
  const { engine } = conv
  const cards = !!(engine.question || engine.approval)
  const streamed = visibleStream(engine.stream)
  const kept = keptNote(conv.kept)
  useEffect(() => {
    const el = ref.current
    if (el) el.scrollTop = el.scrollHeight
  }, [conv.rows, engine.stream, conv.busy, cards, conv.card, conv.err])
  return (
    <div
      ref={ref}
      className="builder-shell__messages"
      role="region"
      tabIndex={0}
      aria-label="Conversation"
    >
      <About />
      {conv.opening.kind === 'new' ? (
        <Assistant text={openingMessage(conv.opening)} />
      ) : (
        <MessageBubble variant="assistant">{openingMessage(conv.opening)}</MessageBubble>
      )}
      <TemplateScheduleChoice conv={conv} />
      {conv.rows.map((row, index) =>
        row.role === 'user' ? (
          <Owner key={index} text={row.text} />
        ) : (
          <Assistant key={index} text={row.text} note={row.note} />
        ),
      )}
      {!conv.noModel && cards && streamed && <Assistant text={streamed} />}
      {!conv.noModel && cards && <Cards conv={conv} />}
      {!conv.noModel &&
        conv.busy &&
        !cards &&
        (streamed ? (
          <Assistant text={streamed} />
        ) : (
          <ThinkingIndicator label={engine.phase ? phaseLabel(engine.phase) : 'Thinking…'} />
        ))}
      {!conv.noModel && conv.err && <ChatNotice tone="error">{conv.err}</ChatNotice>}
      {kept && <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{kept}</p>}
      <div aria-live="polite" className="tw:flex tw:flex-col tw:gap-2">
        {conv.card.note && !conv.busy && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{conv.card.note}</p>
        )}
        {!conv.busy && (
          <TurnCard
            card={conv.card}
            current={patchFields(agent)}
            nameOf={conv.nameOf}
            onAct={conv.act}
          />
        )}
      </div>
    </div>
  )
}

function pickFile(accept: string, onPick: (file: File) => void) {
  const input = document.createElement('input')
  input.type = 'file'
  input.accept = accept
  input.addEventListener('change', () => {
    const picked = input.files?.[0]
    if (picked) onPick(picked)
  })
  input.click()
}

const hasFiles = (event: DragEvent) => Array.from(event.dataTransfer?.types ?? []).includes('Files')

export function BuildPane(props: BuildPaneProps) {
  const conv = useBuildConversation(props)
  const { isNew } = props
  const textarea = useRef<HTMLTextAreaElement | null>(null)
  const zone = useRef<HTMLDivElement | null>(null)
  const state = conv.busy ? 'busy' : conv.noModel ? 'readonly' : 'idle'
  const chips =
    !conv.busy &&
    !conv.noModel &&
    conv.opening.kind === 'new' &&
    !conv.rows.some((row) => row.role === 'user')
      ? DEFAULT_CHIPS
      : []
  const attachLabel = conv.engineTransport
    ? 'Attach a file or a screenshot to the conversation'
    : 'Attach a file to the conversation'
  const placeholder = conv.noModel
    ? 'No AI is configured here — fill the configuration on the right by hand.'
    : conv.file
      ? 'Add a note, or just send it.'
      : 'Tell me what this agent should do — or attach a file…'

  const drop = useFileDropTarget({
    noClick: true,
    noKeyboard: true,
    multiple: true,
    disabled: props.readOnly,
    onFilesChange: (files) => {
      const [first, ...rest] = files
      if (first)
        conv.takeFile(
          first,
          rest.map((file) => file.name),
        )
    },
  })

  const focusBox = () => window.setTimeout(() => textarea.current?.focus(), 0)

  useEffect(() => {
    if (textarea.current) textarea.current.readOnly = conv.noModel
  }, [conv.noModel])

  const paste = useRef(conv)
  paste.current = conv
  useEffect(() => {
    const box = textarea.current
    if (!box) return
    const onPaste = (event: ClipboardEvent) => {
      const data = event.clipboardData
      const pasted = data?.getData('text/plain') ?? ''
      const files = Array.from(data?.files ?? [])
      if (pasted) {
        const keep = paste.current.pasteText(
          box.value,
          box.selectionStart ?? 0,
          box.selectionEnd ?? 0,
          pasted,
        )
        if (keep === null) return
        event.preventDefault()
        paste.current.setDraft(keep)
        return
      }
      const [first, ...rest] = files
      if (!first) return
      event.preventDefault()
      paste.current.takeFile(
        first,
        rest.map((file) => file.name),
      )
    }
    box.addEventListener('paste', onPaste)
    return () => box.removeEventListener('paste', onPaste)
  }, [])

  useEffect(() => {
    const guard = (event: DragEvent) => {
      if (!hasFiles(event)) return
      if (event.target instanceof Node && zone.current?.contains(event.target)) return
      event.preventDefault()
    }
    window.addEventListener('dragover', guard)
    window.addEventListener('drop', guard)
    return () => {
      window.removeEventListener('dragover', guard)
      window.removeEventListener('drop', guard)
    }
  }, [])

  const root = drop.getRootProps()
  return (
    <div
      {...root}
      ref={(node) => {
        zone.current = node
        if (typeof root.ref === 'function') root.ref(node)
      }}
      className={`builder-shell__chat${drop.isDragActive ? ' tw:ring-2 tw:ring-primary' : ''}`}
    >
      {conv.engineName === 'stub' && (
        <Note tone="warn">
          Scripted stand-in — no AI credential is configured (or <code>AGNES_BUILDER_STUB</code> is
          set), so the replies are canned. The panel and Save work normally.
        </Note>
      )}
      {conv.noModel && (
        <Note tone="warn">
          No AI credential is configured, so the assistant cannot draft anything. Fill the
          configuration on the right by hand — saving works normally.
        </Note>
      )}
      {conv.fallbackShown && (
        <Note tone="neutral">
          Answering without the chat engine — replies will not stream and the assistant cannot ask
          you questions. Everything else works the same.
        </Note>
      )}
      <Transcript conv={conv} agent={props.agent} />
      <div className="builder-shell__composer">
        {isNew && !conv.noModel && (
          <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">
            {conv.prefilled && conv.draft === conv.prefilled
              ? 'Press send to let Agnes draft it. Sending saves this agent as a draft.'
              : 'Sending a message saves this agent as a draft.'}
          </p>
        )}
        {!conv.file && chips.length > 0 && (
          <div className="builder-shell__suggestions">
            {chips.map((chip) => (
              <SuggestedPrompt
                key={chip}
                label={chip}
                variant="bubble"
                icon={<></>}
                aria-label={`Put “${chip}” in the message box`}
                onClick={() => {
                  conv.setDraft(chip)
                  window.setTimeout(() => {
                    const box = textarea.current
                    if (!box) return
                    box.focus()
                    box.setSelectionRange(chip.length, chip.length)
                  }, 0)
                }}
              />
            ))}
          </div>
        )}
        <PromptInput
          textareaRef={textarea}
          value={conv.draft}
          onValueChange={conv.setDraft}
          onSend={(text) => {
            if (conv.send(text.trim())) conv.setDraft('')
            focusBox()
          }}
          onAbort={() => {
            conv.stop()
            focusBox()
          }}
          status={conv.busy ? 'streaming' : 'ready'}
          canSubmitEmpty={!!conv.file}
          disableSubmit={state === 'readonly' || props.readOnly}
          disabled={props.readOnly}
          placeholder={placeholder}
          aria-label="Message"
          minRows={2}
          maxRows={6}
          prefix={
            <Button
              variant="invisible"
              size="icon-sm"
              aria-label={attachLabel}
              title={conv.file ? 'One file at a time' : attachLabel}
              disabled={state !== 'idle' || !!conv.file || props.readOnly}
              onClick={() =>
                pickFile(
                  conv.engineTransport ? `${CHAT_FILE_ACCEPT},${IMAGE_ACCEPT}` : CHAT_FILE_ACCEPT,
                  (picked) => conv.takeFile(picked),
                )
              }
            >
              <Paperclip aria-hidden />
            </Button>
          }
          attachments={
            conv.file ? (
              <AttachmentChip
                name={conv.file.name}
                status="ready"
                label={
                  <span className="tw:flex tw:flex-col">
                    <span className="tw:truncate" title={conv.file.name}>
                      {conv.file.name}
                    </span>
                    <span className="tw:text-xs tw:text-muted-foreground">
                      {attachMeta(conv.file)} · {attachPromise(conv.file)}
                    </span>
                  </span>
                }
                onRemove={conv.removeFile}
              />
            ) : undefined
          }
        />
      </div>
    </div>
  )
}
