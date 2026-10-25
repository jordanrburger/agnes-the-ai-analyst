import { Button, Label } from '@keboola/design'
import { useEditorState } from '@tiptap/react'
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import {
  Composer,
  InfoTip,
  Note,
  StateView,
  Timestamp,
  type ComposerHandle,
} from '../../../patterns'
import { toast } from '../../../patterns/toast'
import type { EditorSlotContext } from '../slots'
import { readSelection } from './selection'
import { slideBreaksShown } from './slides'
import { hasSummarizableText, summaryShown } from './summary'
import { QUICK_ACTIONS, storeFor, type HistoryTurn } from './store'

const CHIP_CHARS = 90
const MAX_MESSAGE_CHARS = 500
const STICK_PX = 32

function chipText(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > CHIP_CHARS ? `${flat.slice(0, CHIP_CHARS)}…` : flat
}

function wordCount(text: string): number {
  return text.trim().split(/\s+/).filter(Boolean).length
}

async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text)
    toast.success('Copied to the clipboard')
  } catch {
    toast.error('Could not copy. Select the text above and copy it by hand.')
  }
}

function Waiting({ since }: { since: number | null }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const seconds = since === null ? 0 : Math.max(0, Math.floor((now - since) / 1000))
  return <span>{seconds} s</span>
}

function SentComment({ comment }: { comment: { body: string; truncated: boolean } }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <Label>
        Comment sent to Agnes{comment.truncated ? ' (shortened to 2,000 characters)' : ''}
      </Label>
      <blockquote
        data-testid="sent-comment"
        style={{
          margin: 0,
          paddingLeft: 8,
          borderLeft: '2px solid var(--ds-border-strong)',
          color: 'var(--ds-text-secondary)',
          fontSize: 13,
          whiteSpace: 'pre-wrap',
          overflowWrap: 'anywhere',
        }}
      >
        {comment.body}
      </blockquote>
    </div>
  )
}

function YouSaid({ children }: { children: string }) {
  return (
    <div
      data-testid="assistant-instruction"
      style={{
        alignSelf: 'flex-end',
        maxWidth: '85%',
        fontSize: 13,
        padding: '6px 10px',
        background: 'var(--ds-surface-sunken)',
        borderRadius: 'var(--ds-radius-md)',
        whiteSpace: 'pre-wrap',
        overflowWrap: 'anywhere',
      }}
    >
      {children}
    </div>
  )
}

function Said({ children }: { children: string }) {
  return <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>{children}</p>
}

function ProposalText({ children, muted = false }: { children: string; muted?: boolean }) {
  return (
    <div
      style={{
        fontSize: 13,
        padding: '8px 10px',
        background: 'var(--ds-primary-tint)',
        color: muted ? 'var(--ds-text-secondary)' : 'var(--ds-text-primary)',
        borderRadius: 'var(--ds-radius-md)',
        whiteSpace: 'pre-wrap',
        overflowWrap: 'anywhere',
      }}
    >
      {children}
    </div>
  )
}

function PastTurns({ turns }: { turns: HistoryTurn[] }) {
  return (
    <>
      {turns.map((turn, index) => {
        const before = turns[index - 1]
        const repeated = before !== undefined && before.proposal_markdown === turn.proposal_markdown
        return (
          <div
            key={index}
            data-testid="assistant-past-turn"
            style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
          >
            <YouSaid>{turn.instruction}</YouSaid>
            {turn.reply && <Said>{turn.reply}</Said>}
            {turn.proposal_markdown && !repeated && (
              <ProposalText muted>{turn.proposal_markdown}</ProposalText>
            )}
          </div>
        )
      })}
    </>
  )
}

export function AssistantPanel({
  context,
  configured,
}: {
  context: EditorSlotContext
  configured: boolean
}) {
  const store = storeFor(context.editor)
  const state = useSyncExternalStore(store.subscribe, store.get)
  const reading = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => readSelection(editor),
  })
  const hasSelection = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => !editor.state.selection.empty,
  })
  const followUps = useEditorState({
    editor: context.editor,
    selector: () => store.canFollowUp(context),
  })
  const breaksShown = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => slideBreaksShown(editor),
  })
  const summaryOpen = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => summaryShown(editor),
  })
  const canSummarize = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => hasSummarizableText(editor.state.doc),
  })
  const [message, setMessage] = useState('')
  const composer = useRef<ComposerHandle | null>(null)
  const scroller = useRef<HTMLDivElement | null>(null)
  const stuck = useRef(true)
  const wasPending = useRef(false)
  const editor = context.editor
  const pending = state.phase === 'pending'

  useEffect(() => {
    store.observeSelection(editor, reading)
  }, [store, editor, reading])

  useEffect(() => () => store.endThread(editor), [store, editor])

  useEffect(() => {
    store.syncThread(context)
  })

  useEffect(() => {
    if (wasPending.current && !pending) composer.current?.focus()
    wasPending.current = pending
  }, [pending])

  const shownKey = `${state.turns.length}:${state.phase}:${state.requestId ?? ''}:${state.proposal ?? ''}:${state.answer ?? ''}`
  useEffect(() => {
    const el = scroller.current
    if (el && stuck.current) el.scrollTop = el.scrollHeight
  }, [shownKey])

  if (!configured) {
    return (
      <StateView
        state="blocked"
        message="No AI model is configured on this instance. Ask an admin to set one in the AI settings."
      />
    )
  }

  const conversing = state.inThread && state.proposal !== null
  const summarizing = state.phase === 'summary'
  const canAsk = summarizing
    ? summaryOpen && state.canApply && !pending
    : conversing
      ? followUps && !pending
      : reading.ok && !pending
  const showProposal =
    state.proposal !== null && (state.phase === 'proposal' || (pending && state.followup))
  const focusInput = () => composer.current?.focus()
  const sendMessage = (text: string) => {
    if (!canAsk || !text.trim()) return
    if (summarizing) store.followUpSummary(context, { message: text })
    else if (conversing) store.followUp(context, { message: text })
    else store.send(context, { message: text })
    setMessage('')
  }

  const current = state.phase === 'proposal' || state.phase === 'summary'
  let past = current ? state.turns.slice(0, -1) : state.turns
  while (
    state.proposal !== null &&
    past.length > 0 &&
    past[past.length - 1]?.proposal_markdown === state.proposal
  ) {
    past = past.slice(0, -1)
  }
  const showAsked =
    state.asked !== '' &&
    (pending ||
      state.phase === 'reply' ||
      state.phase === 'proposal' ||
      state.phase === 'slides' ||
      state.phase === 'summary')
  const empty = state.phase === 'idle' && past.length === 0
  const selectionMode = !conversing && !summarizing
  const words = reading.ok ? wordCount(reading.text) : 0

  const label = summarizing
    ? 'Ask for a change to this summary'
    : conversing
      ? 'Ask for a change to this proposal'
      : 'Or tell Agnes what to do'
  const placeholder =
    !canAsk && !pending
      ? 'Select text in the document to write to Agnes.'
      : summarizing
        ? 'For example: make it shorter, or less formal.'
        : 'For example: make it friendlier, or explain it to a new colleague.'

  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        height: '100%',
        minHeight: 0,
        gap: 10,
      }}
    >
      <div
        ref={scroller}
        data-testid="assistant-conversation"
        aria-live="polite"
        onScroll={(event) => {
          const el = event.currentTarget
          stuck.current = el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_PX
        }}
        style={{
          flex: '1 1 auto',
          minHeight: 120,
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        {empty && (
          <span style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
            Select some text and Agnes can rewrite or shorten it, or ask her to split the whole
            document into slides or add a summary.
          </span>
        )}

        <PastTurns turns={past} />

        {showAsked && <YouSaid>{state.asked}</YouSaid>}

        {pending && (
          <>
            <StateView state="loading" message={`Agnes is working on “${chipText(state.asked)}”`} />
            <Note tone="neutral">
              Agnes is still working. If you cancel, the answer may still arrive and count toward
              your daily limit.
            </Note>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => store.cancel(context.editor)}
              >
                Cancel waiting
              </Button>
              <span aria-hidden="true" style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
                <Waiting since={state.startedAt} />
              </span>
            </div>
          </>
        )}

        {(state.phase === 'failed' || state.phase === 'dropped' || state.phase === 'proposal') &&
          state.failure && (
            <Note tone={state.failure.tone === 'danger' ? 'danger' : 'warn'}>
              {state.failure.message}
              {state.failure.resetsAt ? (
                <>
                  {' '}
                  It resets <Timestamp value={state.failure.resetsAt} mode="absolute" />.
                </>
              ) : null}
            </Note>
          )}

        {state.phase === 'reply' && (
          <>
            {state.comment && <SentComment comment={state.comment} />}
            <Said>{state.reply}</Said>
            <div>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => {
                  store.reset(context.editor)
                  focusInput()
                }}
              >
                Dismiss
              </Button>
            </div>
          </>
        )}

        {showProposal && state.proposal !== null && (
          <>
            {state.comment && <SentComment comment={state.comment} />}
            {state.reply && <Said>{state.reply}</Said>}
            <ProposalText>{state.proposal}</ProposalText>
            {state.answer && <Said>{`Agnes replied: ${state.answer}`}</Said>}
            {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
            {conversing && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {QUICK_ACTIONS.map((item) => (
                  <Button
                    key={item.value}
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={!canAsk}
                    onClick={() => store.followUp(context, { action: item.value })}
                  >
                    {item.label}
                  </Button>
                ))}
              </div>
            )}
            <div style={{ display: 'flex', gap: 8 }}>
              {state.canApply && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  disabled={pending}
                  onClick={() => {
                    store.accept(context)
                    if (store.get().phase !== 'applied') focusInput()
                  }}
                >
                  Accept
                </Button>
              )}
              {!state.canApply && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  disabled={pending}
                  onClick={() => {
                    void copyText(state.proposal ?? '')
                    focusInput()
                  }}
                >
                  Copy text
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                size="small"
                disabled={pending}
                onClick={() => {
                  store.reject(context)
                  focusInput()
                }}
              >
                Reject
              </Button>
            </div>
          </>
        )}

        {state.phase === 'slides' && state.slides && (
          <>
            {state.reply && <Said>{state.reply}</Said>}
            <span style={{ fontSize: 13 }}>
              Agnes marked{' '}
              {state.slides.breaks === 1 ? '1 page break' : `${state.slides.breaks} page breaks`} in
              the document, which makes {state.slides.slides} slides. Accepting also switches the
              page to Slides.
            </span>
            {!breaksShown && (
              <Note tone="warn">The document changed. Reject this and ask again.</Note>
            )}
            {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
            <div style={{ display: 'flex', gap: 8 }}>
              {state.canApply && breaksShown && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  onClick={() => store.accept(context)}
                >
                  Accept
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => {
                  store.reject(context)
                  focusInput()
                }}
              >
                Reject
              </Button>
            </div>
          </>
        )}

        {state.phase === 'summary' && state.proposal !== null && (
          <>
            {state.reply && <Said>{state.reply}</Said>}
            <ProposalText>{state.proposal}</ProposalText>
            {state.answer && <Said>{`Agnes replied: ${state.answer}`}</Said>}
            {state.failure && (
              <Note tone={state.failure.tone === 'danger' ? 'danger' : 'warn'}>
                {state.failure.message}
              </Note>
            )}
            {!summaryOpen && (
              <Note tone="warn">The document changed. Reject this and ask again.</Note>
            )}
            {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
            <div style={{ display: 'flex', gap: 8 }}>
              {state.canApply && summaryOpen && (
                <Button
                  type="button"
                  variant="primary"
                  size="small"
                  onClick={() => store.accept(context)}
                >
                  Accept
                </Button>
              )}
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => {
                  store.reject(context)
                  focusInput()
                }}
              >
                Reject
              </Button>
            </div>
          </>
        )}

        {state.phase === 'applied' && state.appliedSummary && (
          <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
            Summary added. Undo removes it.
          </span>
        )}

        {state.phase === 'applied' && state.appliedSlides && (
          <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
            Split into slides. Undo removes the page breaks. The page stays in Slides mode: use the
            Document / Slides toggle to switch it back.
          </span>
        )}

        {state.phase === 'applied' && !state.appliedSlides && !state.appliedSummary && (
          <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
            Applied. Undo brings the original text back.
            {state.viaComment
              ? " Mark the comment as Addressed on the published page when you're happy."
              : ''}
          </span>
        )}
      </div>

      <div
        style={{
          flex: 'none',
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
          paddingBottom: 12,
          position: 'sticky',
          bottom: 0,
          background: 'var(--ds-surface)',
        }}
      >
        {selectionMode && (
          <>
            <span
              data-testid="assistant-context"
              style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}
            >
              {reading.ok
                ? `On the selected text (${words} ${words === 1 ? 'word' : 'words'})`
                : hasSelection
                  ? reading.reason
                  : 'On the whole document'}
            </span>
            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
              {reading.ok ? (
                QUICK_ACTIONS.map((item) => (
                  <Button
                    key={item.value}
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={!canAsk}
                    onClick={() => store.send(context, { action: item.value })}
                  >
                    {item.label}
                  </Button>
                ))
              ) : (
                <>
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={pending}
                    onClick={() => store.sendSlides(context)}
                  >
                    Split into slides
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    disabled={pending || !canSummarize}
                    onClick={() => store.sendSummary(context)}
                  >
                    Add a summary at the top
                  </Button>
                  <InfoTip label="What is sent to Agnes">
                    <span style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      <span>
                        Split into slides: Agnes only picks where each slide starts. Your text is
                        not changed.
                      </span>
                      <span>
                        Add a summary at the top: the document is sent to the AI model without code,
                        images or embedded blocks. You accept the text before it is added.
                      </span>
                      {!canSummarize && (
                        <span>Write something first, then ask Agnes for a summary.</span>
                      )}
                    </span>
                  </InfoTip>
                </>
              )}
            </div>
          </>
        )}
        <Composer
          ref={composer}
          label={label}
          placeholder={placeholder}
          value={message}
          onChange={(value) => setMessage(value.slice(0, MAX_MESSAGE_CHARS))}
          onSubmit={sendMessage}
          busy={pending}
          disabled={!canAsk}
          maxRows={6}
        />
      </div>
    </div>
  )
}
