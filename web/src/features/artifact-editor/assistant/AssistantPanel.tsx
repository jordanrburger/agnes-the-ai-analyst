import { Button, Label, Textarea } from '@keboola/design'
import { useEditorState } from '@tiptap/react'
import { useEffect, useId, useState, useSyncExternalStore } from 'react'
import { Note, StateView, Timestamp } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import type { EditorSlotContext } from '../slots'
import { readSelection } from './selection'
import { slideBreaksShown } from './slides'
import { hasSummarizableText, summaryShown } from './summary'
import { QUICK_ACTIONS, storeFor } from './store'

const CHIP_CHARS = 90

function chipText(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > CHIP_CHARS ? `${flat.slice(0, CHIP_CHARS)}…` : flat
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
  const messageId = useId()
  const editor = context.editor

  useEffect(() => {
    store.observeSelection(editor, reading)
  }, [store, editor, reading])

  useEffect(() => () => store.endThread(editor), [store, editor])

  useEffect(() => {
    store.syncThread(context)
  })

  if (!configured) {
    return (
      <StateView
        state="blocked"
        message="No AI model is configured on this instance. Ask an admin to set one in the AI settings."
      />
    )
  }

  const pending = state.phase === 'pending'
  const conversing = state.inThread && state.proposal !== null
  const summarizing = state.phase === 'summary'
  const canAsk = summarizing
    ? summaryOpen && state.canApply && !pending
    : conversing
      ? followUps && !pending
      : reading.ok && !pending
  const showProposal =
    state.proposal !== null && (state.phase === 'proposal' || (pending && state.followup))
  const focusInput = () => document.getElementById(messageId)?.focus()
  const sendMessage = () => {
    if (!canAsk || !message.trim()) return
    if (summarizing) store.followUpSummary(context, { message })
    else if (conversing) store.followUp(context, { message })
    else store.send(context, { message })
    setMessage('')
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Whole document</Label>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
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
        </div>
        <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          Split into slides: Agnes only picks where each slide starts. Your text is not changed.
        </span>
        <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          Add a summary at the top: the document is sent to the AI model without code, images or
          embedded blocks. You accept the text before it is added.
        </span>
        {!canSummarize && (
          <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
            Write something first, then ask Agnes for a summary.
          </span>
        )}
      </div>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Selected text</Label>
        {reading.ok ? (
          <span
            style={{
              fontSize: 13,
              padding: '6px 10px',
              background: 'var(--ds-surface-sunken)',
              borderRadius: 'var(--ds-radius-md)',
              color: 'var(--ds-text-secondary)',
              overflowWrap: 'anywhere',
            }}
          >
            {chipText(reading.text)}
          </span>
        ) : (
          <span style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>{reading.reason}</span>
        )}
      </div>

      {!conversing && !summarizing && (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
          {QUICK_ACTIONS.map((item) => (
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
          ))}
        </div>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label htmlFor={messageId}>
          {summarizing
            ? 'Ask for a change to this summary'
            : conversing
              ? 'Ask for a change to this proposal'
              : 'Or tell Agnes what to do'}
        </Label>
        <Textarea
          id={messageId}
          value={message}
          onValueChange={setMessage}
          minRows={2}
          maxRows={6}
          maxLength={500}
          placeholder={
            summarizing
              ? 'For example: make it shorter, or less formal.'
              : 'For example: make it friendlier, or explain it to a new colleague.'
          }
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault()
              sendMessage()
            }
          }}
        />
        <div>
          <Button
            type="button"
            variant="primary"
            size="small"
            isLoading={pending}
            disabled={!canAsk || !message.trim()}
            onClick={sendMessage}
          >
            Send
          </Button>
        </div>
      </div>

      <div aria-live="polite" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {pending && (
          <StateView state="loading" message={`Agnes is working on “${chipText(state.asked)}”`} />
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
            <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>{state.reply}</p>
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
            {state.reply && (
              <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>{state.reply}</p>
            )}
            <div
              style={{
                fontSize: 13,
                padding: '8px 10px',
                background: 'var(--ds-primary-tint)',
                color: 'var(--ds-text-primary)',
                borderRadius: 'var(--ds-radius-md)',
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
              }}
            >
              {state.proposal}
            </div>
            {state.answer && (
              <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>
                Agnes replied: {state.answer}
              </p>
            )}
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
            {state.reply && (
              <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>{state.reply}</p>
            )}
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
            {state.reply && (
              <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>{state.reply}</p>
            )}
            <div
              style={{
                fontSize: 13,
                padding: '8px 10px',
                background: 'var(--ds-primary-tint)',
                color: 'var(--ds-text-primary)',
                borderRadius: 'var(--ds-radius-md)',
                whiteSpace: 'pre-wrap',
                overflowWrap: 'anywhere',
              }}
            >
              {state.proposal}
            </div>
            {state.answer && (
              <p style={{ margin: 0, fontSize: 14, whiteSpace: 'pre-wrap' }}>
                Agnes replied: {state.answer}
              </p>
            )}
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

      {pending && (
        <>
          <Note tone="neutral">
            Agnes is still working. If you cancel, the answer may still arrive and count toward your
            daily limit.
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
    </div>
  )
}
