import { Button, ButtonInline, Label, MessageBubble, ThinkingIndicator } from '@keboola/design'
import type { Editor } from '@tiptap/core'
import { useEditorState } from '@tiptap/react'
import {
  Fragment,
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react'
import { parseEmphasis } from './emphasis'
import {
  DIFF_ADDED_STYLE as ADDED_STYLE,
  DIFF_REMOVED_STYLE as REMOVED_STYLE,
  wordDiff,
  type DiffLine,
} from '../../../patterns/lineDiff'
import { SparklesIcon } from '@keboola/design/icons'
import { SectionEmpty } from '../../../patterns/SectionEmpty'
import type { EditRow } from './blockEdit'
import { editShown, focusEditBlock } from './editPreview'
import {
  CollapsibleList,
  Composer,
  ConfirmAction,
  InfoTip,
  Note,
  StateView,
  Timestamp,
  type ComposerHandle,
} from '../../../patterns'
import { copyText } from '../../../patterns/useCopy'
import type { EditorSlotContext } from '../slots'
import { readSelection } from './selection'
import { slideBreaksShown } from './slides'
import { hasSummarizableText, summaryShown } from './summary'
import {
  QUICK_ACTIONS,
  storeFor,
  type AssistantFailure,
  type DiagramProposal,
  type TranscriptEntry,
} from './store'
import { pluralize } from '../../../patterns/pluralize'

const CHIP_CHARS = 90
const CONTEXT_CHARS = 80
const MAX_MESSAGE_CHARS = 500
const STICK_PX = 32

function chipText(text: string): string {
  const flat = text.replace(/\s+/g, ' ').trim()
  return flat.length > CHIP_CHARS ? `${flat.slice(0, CHIP_CHARS)}…` : flat
}

function wordCount(text: string): number {
  return text.trim().split(/\s+/).filter(Boolean).length
}

const copyProposal = (text: string) =>
  copyText(text, {
    copied: 'Copied to the clipboard',
    failed: 'Could not copy. Select the text above and copy it by hand.',
  })

const COST_NOTE_AFTER_S = 20

function WaitingRow({
  since,
  onCancel,
  onGrow,
}: {
  since: number | null
  onCancel: () => void
  onGrow: () => void
}) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const seconds = since === null ? 0 : Math.max(0, Math.floor((now - since) / 1000))
  const showCost = seconds >= COST_NOTE_AFTER_S
  useEffect(() => {
    if (showCost) onGrow()
  }, [showCost, onGrow])
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }}>
        <ThinkingIndicator label="Agnes is working on it" />
        <span aria-hidden="true" style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          · {seconds} s
        </span>
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-label="Cancel waiting"
          onClick={onCancel}
        >
          Cancel
        </Button>
      </div>
      {showCost && (
        <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          Still working. If you cancel, the answer may still arrive and count toward your daily
          limit.
        </span>
      )}
    </div>
  )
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

export function CommentFocus({
  link,
  id,
  applied,
}: {
  link: NonNullable<EditorSlotContext['comments']>
  id: string
  applied: boolean
}) {
  const kept = useRef<{ id: string; ref: ReturnType<typeof link.get> }>({ id, ref: null })
  const live = link.get(id)
  if (kept.current.id !== id) kept.current = { id, ref: null }
  if (live) kept.current.ref = live
  const ref = live ?? kept.current.ref
  const [resolved, setResolved] = useState<string | null>(null)
  if (!ref) return null
  const done = resolved === id || !ref.open
  return (
    <div
      data-testid="comment-focus"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '10px 12px',
        borderRadius: 'var(--ds-radius-md)',
        background: 'var(--ds-surface-sunken)',
      }}
    >
      <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
        {ref.author ? `Fixing ${ref.author}’s comment` : 'Fixing a comment'}
      </span>
      {ref.quote && (
        <span
          style={{
            paddingLeft: 8,
            borderLeft: '2px solid var(--ds-border-strong)',
            fontSize: 13,
            color: 'var(--ds-text-secondary)',
            overflowWrap: 'anywhere',
          }}
        >
          {ref.quote}
        </span>
      )}
      <span style={{ fontSize: 13, overflowWrap: 'anywhere' }}>{ref.body}</span>
      <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', marginLeft: -12 }}>
        <Button type="button" variant="invisible" size="small" onClick={() => link.show(id)}>
          Back to comment
        </Button>
        {applied && !done && (
          <Button
            type="button"
            variant="invisible"
            size="small"
            onClick={() => {
              setResolved(id)
              link.resolve(id)
            }}
          >
            Resolve on publish
          </Button>
        )}
        {applied && resolved === id && (
          <span
            role="status"
            style={{ alignSelf: 'center', fontSize: 13, color: 'var(--ds-text-muted)' }}
          >
            Resolves when you publish
          </span>
        )}
      </div>
    </div>
  )
}

function ProposalText({
  children,
  live,
  emphasis = false,
  editor,
}: {
  children: string
  live: boolean
  emphasis?: boolean
  editor?: Editor
}) {
  return (
    <div
      data-testid={live ? 'assistant-proposal' : 'assistant-past-proposal'}
      style={{
        fontSize: 13,
        padding: 'var(--space-2) var(--space-3)',
        background: 'var(--ds-primary-tint)',
        color: live ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
        borderRadius: 'var(--ds-radius-md)',
        whiteSpace: 'pre-wrap',
        overflowWrap: 'anywhere',
      }}
    >
      {emphasis && editor ? <Emphasised editor={editor} text={children} /> : children}
    </div>
  )
}

function Emphasised({ editor, text }: { editor: Editor; text: string }) {
  return (
    <>
      {parseEmphasis(editor, text).map((segment, index) => {
        let node: ReactNode = segment.text
        if (segment.em) node = <em>{node}</em>
        if (segment.strong) node = <strong>{node}</strong>
        return <Fragment key={index}>{node}</Fragment>
      })}
    </>
  )
}

function DiagramCard({ diagram, live }: { diagram: DiagramProposal; live: boolean }) {
  return (
    <div
      data-testid={live ? 'assistant-proposal' : 'assistant-past-proposal'}
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 'var(--space-2)',
        padding: 'var(--space-2) var(--space-3)',
        background: 'var(--ds-primary-tint)',
        borderRadius: 'var(--ds-radius-md)',
        opacity: live ? 1 : 0.7,
      }}
    >
      <span style={{ fontSize: 13, fontWeight: 600, overflowWrap: 'anywhere' }}>
        {diagram.caption}
      </span>
      <img
        src={diagram.src}
        alt={diagram.caption}
        style={{
          display: 'block',
          width: '100%',
          height: 'auto',
          background: '#ffffff',
          borderRadius: 'var(--ds-radius-md)',
        }}
      />
    </div>
  )
}

function ProposalActions({
  live,
  onAccept,
  onAskAgain,
  onReject,
}: {
  live: boolean
  onAccept: () => void
  onAskAgain: () => void
  onReject: () => void
}) {
  return (
    <div style={{ display: 'flex', gap: 8 }}>
      {live ? (
        <Button type="button" variant="primary" size="small" onClick={onAccept}>
          Accept
        </Button>
      ) : (
        <Button type="button" variant="primary" size="small" onClick={onAskAgain}>
          Ask again
        </Button>
      )}
      <Button type="button" variant="secondary" size="small" onClick={onReject}>
        Reject
      </Button>
    </div>
  )
}

function FailureNote({ failure }: { failure: AssistantFailure }) {
  return (
    <Note tone={failure.tone === 'danger' ? 'danger' : 'warn'}>
      {failure.message}
      {failure.resetsAt ? (
        <>
          {' '}
          It resets <Timestamp value={failure.resetsAt} mode="absolute" />.
        </>
      ) : null}
    </Note>
  )
}

const OUTCOME_TEXT: Record<string, string> = {
  dismissed: 'Dismissed',
  superseded: 'Replaced by a newer proposal',
}

const BODY_STYLE = {
  fontSize: 13,
  whiteSpace: 'pre-wrap',
  overflowWrap: 'anywhere',
} as const

function Marked({ parts, side }: { parts: DiffLine[]; side: 'added' | 'removed' }) {
  return (
    <>
      {parts.map((part, index) => {
        if (part.kind === 'same') return <Fragment key={index}>{part.text}</Fragment>
        if (part.kind !== side) return null
        return side === 'added' ? (
          <ins key={index} style={ADDED_STYLE}>
            {part.text}
          </ins>
        ) : (
          <del key={index} style={REMOVED_STYLE}>
            {part.text}
          </del>
        )
      })}
    </>
  )
}

function DiffText({ before, after }: { before: string; after: string }) {
  const parts = wordDiff(before, after)
  return (
    <div
      data-testid="assistant-edit-diff"
      style={{ ...BODY_STYLE, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}
    >
      <div>
        <Label>Before</Label>
        <div>{parts ? <Marked parts={parts} side="removed" /> : before}</div>
      </div>
      <div>
        <Label>After</Label>
        <div>{parts ? <Marked parts={parts} side="added" /> : after}</div>
      </div>
    </div>
  )
}

function RowDetail({ row, editor }: { row: EditRow; editor: Editor }) {
  const where = (label: string, value: string | null) =>
    value === null ? null : (
      <span style={{ fontSize: 13 }}>
        <strong>{label}:</strong> {value}
      </span>
    )
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
      {row.kind === 'replace' && <DiffText before={row.before ?? ''} after={row.added ?? ''} />}
      {row.kind === 'delete' && (
        <del
          data-testid="assistant-edit-removed"
          style={{ ...BODY_STYLE, ...REMOVED_STYLE, display: 'block' }}
        >
          {row.removed}
        </del>
      )}
      {row.kind === 'insert' && (
        <div data-testid="assistant-edit-added" style={{ ...BODY_STYLE, ...ADDED_STYLE }}>
          {row.added}
        </div>
      )}
      {row.kind === 'move' && (
        <>
          {where('From', row.from)}
          {where('To', row.to)}
        </>
      )}
      <div>
        <ButtonInline color="link" onClick={() => focusEditBlock(editor, row.index ?? 0)}>
          Show in the document
        </ButtonInline>
      </div>
    </div>
  )
}

const OPEN_ROWS = 3

function EditChanges({ rows, editor }: { rows: EditRow[]; editor: Editor }) {
  return (
    <div data-testid="assistant-edit-changes">
      <CollapsibleList
        label="Proposed changes"
        initialCount={rows.length}
        wrap
        items={rows.map((row) => ({
          id: row.id,
          summary: row.title,
          detail: <RowDetail row={row} editor={editor} />,
          defaultOpen: rows.length <= OPEN_ROWS,
        }))}
      />
    </div>
  )
}

function Turn({
  entry,
  live,
  editor,
  onAskAgain,
  changes,
}: {
  entry: TranscriptEntry
  live: boolean
  editor: Editor
  onAskAgain: () => void
  changes?: ReactNode
}) {
  const settled = entry.proposal !== null && entry.outcome ? OUTCOME_TEXT[entry.outcome] : undefined
  return (
    <div
      data-testid="assistant-turn"
      style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}
    >
      {entry.instruction && <MessageBubble variant="user">{entry.instruction}</MessageBubble>}
      {entry.comment && <SentComment comment={entry.comment} />}
      {entry.reply && <MessageBubble variant="assistant">{entry.reply}</MessageBubble>}
      {entry.placement && (
        <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>{entry.placement}</span>
      )}
      {changes ? (
        changes
      ) : entry.diagram ? (
        <DiagramCard diagram={entry.diagram} live={live} />
      ) : (
        entry.proposal !== null && (
          <ProposalText live={live} emphasis={entry.summary === true} editor={editor}>
            {entry.proposal}
          </ProposalText>
        )
      )}
      {settled && <Note tone="neutral">{settled}</Note>}
      {entry.stored === true && entry.proposal !== null && entry.outcome === 'open' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Note tone="neutral">
            Not applied. The proposal cannot be accepted after the editor was closed.
          </Note>
          {entry.kind !== 'slides' && entry.kind !== 'summary' && (
            <Button type="button" variant="secondary" size="small" onClick={onAskAgain}>
              Ask again
            </Button>
          )}
        </div>
      )}
      {entry.failure && <FailureNote failure={entry.failure} />}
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
  const diagramLive = useEditorState({
    editor: context.editor,
    selector: () => store.diagramLive(context),
  })
  const editOpen = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => editShown(editor),
  })
  const rewriteState = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => store.rewriteStatus(editor),
  })
  const [message, setMessage] = useState('')
  const [confirmNew, setConfirmNew] = useState(false)
  const [historyHint, setHistoryHint] = useState(false)
  const [clearing, setClearing] = useState(false)
  const composer = useRef<ComposerHandle | null>(null)
  const root = useRef<HTMLDivElement | null>(null)
  const scroller = useRef<HTMLDivElement | null>(null)
  const stuck = useRef(true)
  const focusInside = useRef(false)
  const wasPending = useRef(false)
  const editor = context.editor
  const pending = state.phase === 'pending'

  useEffect(() => {
    store.observeSelection(editor, reading)
  }, [store, editor, reading])

  useEffect(() => () => store.endThread(editor), [store, editor])

  const latest = useRef(context)
  useEffect(() => {
    latest.current = context
  })
  useEffect(() => {
    store.loadChat(latest.current)
  }, [store, context.workingCopyId])

  useEffect(() => {
    store.syncThread(context)
  })

  useEffect(() => {
    if (wasPending.current && !pending) {
      const active = document.activeElement
      const elsewhere =
        active !== null && active !== document.body && !root.current?.contains(active)
      if (focusInside.current && !elsewhere) composer.current?.focus()
    }
    wasPending.current = pending
  }, [pending])

  useEffect(() => {
    if (pending) stuck.current = true
  }, [pending])

  const shownKey = [
    state.transcript.length,
    state.phase,
    state.requestId ?? '',
    state.proposal ?? '',
    state.applyNote ?? '',
    state.failure?.message ?? '',
    pending ? 'waiting' : '',
  ].join(':')
  useEffect(() => {
    const el = scroller.current
    if (el && stuck.current) el.scrollTop = el.scrollHeight
  }, [shownKey])

  const followBottom = useCallback(() => {
    const el = scroller.current
    if (el && stuck.current) el.scrollTop = el.scrollHeight
  }, [])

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
  const diagramming = state.phase === 'diagram'
  const canAsk = summarizing
    ? state.canApply && !pending
    : conversing
      ? followUps && !pending
      : !pending
  const focusInput = () => composer.current?.focus()
  const sendMessage = (text: string) => {
    if (!canAsk || !text.trim()) return
    stuck.current = true
    setMessage('')
    setHistoryHint(false)
    store.sendRouted(context, {
      message: text,
      onRefused: () => setMessage((current) => (current.trim() === '' ? text : current)),
    })
  }

  const empty = state.phase === 'idle' && state.transcript.length === 0
  const selectionChips = reading.ok && !conversing && !summarizing
  const blocked = message.trim() !== '' && !canAsk && !pending
  const blockedHint = 'This proposal can no longer be changed, so this cannot be sent.'
  const words = reading.ok ? wordCount(reading.text) : 0

  let contextLine = 'On the whole document'
  if (diagramming) {
    contextLine = 'On the proposed diagram'
  } else if (summarizing) {
    contextLine = 'On the proposed summary'
  } else if (conversing) {
    contextLine = 'On the proposal'
  } else if (reading.ok) {
    const flat = chipText(reading.text)
    const shown = flat.length > CONTEXT_CHARS ? `${flat.slice(0, CONTEXT_CHARS)}…` : flat
    contextLine = `On “${shown}” (${pluralize(words, 'word')})`
  }

  const label = summarizing
    ? 'Ask for a change to this summary'
    : conversing
      ? 'Ask for a change to this proposal'
      : 'Or tell Agnes what to do'
  const placeholder = summarizing
    ? 'For example: make it shorter, or less formal.'
    : !reading.ok && !conversing
      ? 'Ask Agnes about the document, or ask her to add something'
      : 'For example: make it friendlier, or explain it to a new colleague.'
  const stack = { display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' } as const
  const row = { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 } as const

  return (
    <div
      ref={root}
      onFocus={() => {
        focusInside.current = true
      }}
      onBlur={(event) => {
        if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget as Node)) {
          focusInside.current = false
        }
      }}
      style={{
        display: 'flex',
        flexDirection: 'column',
        flex: '1 1 auto',
        minHeight: 0,
        gap: 'var(--space-2)',
      }}
    >
      <div
        ref={scroller}
        data-testid="assistant-conversation"
        role="log"
        aria-live="polite"
        onScroll={(event) => {
          const el = event.currentTarget
          stuck.current = el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_PX
        }}
        style={{
          flex: '1 1 0',
          minHeight: 0,
          overflowY: 'auto',
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-3)',
        }}
      >
        <div
          data-testid="assistant-conversation-content"
          style={{
            marginTop: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 'var(--space-3)',
          }}
        >
          {(state.transcript.length > 0 || pending) && (
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <Button
                type="button"
                variant="invisible"
                size="small"
                onClick={() => setConfirmNew(true)}
              >
                New conversation
              </Button>
            </div>
          )}
          {state.chatStatus === 'loading' && state.transcript.length === 0 && (
            <ThinkingIndicator label="Loading the conversation" />
          )}
          {state.chatStatus === 'failed' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Note tone="warn">Could not load the conversation.</Note>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => store.loadChat(context)}
              >
                Try again
              </Button>
            </div>
          )}
          {historyHint && (
            <Note tone="neutral">
              Edit the request if needed and send it. Select text first if it should apply to a
              selection.
            </Note>
          )}
          {state.saveNotice && (
            <Note tone="warn">
              This answer could not be saved to the conversation. It will be missing after you
              reload.
            </Note>
          )}
          {empty && (
            <SectionEmpty icon={<SparklesIcon />} title="Ask Agnes about this document">
              She answers questions, writes new parts and rewrites text you select. Nothing changes
              until you accept it.
            </SectionEmpty>
          )}

          {state.commentId && context.comments && state.phase !== 'idle' && (
            <CommentFocus
              link={context.comments}
              id={state.commentId}
              applied={state.phase === 'applied'}
            />
          )}

          {state.transcript.map((entry, index) => (
            <Turn
              key={entry.turnId ?? index}
              entry={entry}
              live={index === state.liveEntry}
              editor={context.editor}
              onAskAgain={() => {
                const text = store.askFromHistory(index)
                if (text === null) return
                setMessage(text)
                setHistoryHint(true)
                focusInput()
              }}
              changes={
                index === state.liveEntry && state.phase === 'edit' && state.edit ? (
                  <EditChanges rows={state.edit.rows} editor={context.editor} />
                ) : undefined
              }
            />
          ))}

          {!pending && store.canRetry() && (
            <div>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => store.askAgain(context)}
              >
                Try again
              </Button>
            </div>
          )}

          {pending && (
            <>
              <MessageBubble variant="user">{state.asked}</MessageBubble>
              <WaitingRow
                since={state.startedAt}
                onCancel={() => store.cancel(context.editor)}
                onGrow={followBottom}
              />
            </>
          )}

          {!pending && state.phase === 'reply' && (
            <div>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => {
                  store.reject(context)
                  focusInput()
                }}
              >
                Dismiss
              </Button>
            </div>
          )}

          {!pending && state.phase === 'proposal' && state.proposal !== null && (
            <>
              {rewriteState === 'edited' && (
                <Note tone="warn">
                  The text you asked about was edited, so this proposal no longer fits it.
                </Note>
              )}
              {rewriteState === 'deleted' && (
                <Note tone="warn">The text you asked about was deleted.</Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              {conversing && (
                <div style={row}>
                  {QUICK_ACTIONS.map((item) => (
                    <Button
                      key={item.value}
                      type="button"
                      variant="secondary"
                      size="small"
                      disabled={pending}
                      disabledReason={
                        canAsk || pending
                          ? undefined
                          : 'Apply or discard the current suggestion first.'
                      }
                      onClick={() => store.followUp(context, { action: item.value })}
                    >
                      {item.label}
                    </Button>
                  ))}
                </div>
              )}
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {rewriteState === 'edited' ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => store.askRewriteAgain(context)}
                  >
                    Ask again
                  </Button>
                ) : rewriteState === 'deleted' ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => {
                      store.insertInstead(context)
                      if (store.get().phase !== 'applied') focusInput()
                    }}
                  >
                    Insert instead
                  </Button>
                ) : state.canApply ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => {
                      store.accept(context)
                      if (store.get().phase !== 'applied') focusInput()
                    }}
                  >
                    Accept
                  </Button>
                ) : (
                  <>
                    {state.canInsertBelow && (
                      <Button
                        type="button"
                        variant="primary"
                        size="small"
                        onClick={() => {
                          store.insertBelow(context)
                          if (store.get().phase !== 'applied') focusInput()
                        }}
                      >
                        Insert below the selection
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant={state.canInsertBelow ? 'secondary' : 'primary'}
                      size="small"
                      onClick={() => {
                        void copyProposal(state.proposal ?? '')
                        focusInput()
                      }}
                    >
                      Copy text
                    </Button>
                  </>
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

          {!pending && state.phase === 'diagram' && state.diagram !== null && (
            <>
              {!diagramLive && state.canApply && (
                <Note tone="warn">
                  The paragraph changed, so this diagram can no longer be added.
                </Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              <ProposalActions
                live={state.canApply && diagramLive}
                onAccept={() => store.accept(context)}
                onAskAgain={() => store.askAgain(context)}
                onReject={() => {
                  store.reject(context)
                  focusInput()
                }}
              />
            </>
          )}

          {!pending && state.phase === 'insert' && state.insertion !== null && (
            <>
              {!diagramLive && state.canApply && (
                <Note tone="warn">The paragraph changed, so this text can no longer be added.</Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              <ProposalActions
                live={state.canApply && diagramLive}
                onAccept={() => store.accept(context)}
                onAskAgain={() => store.askAgain(context)}
                onReject={() => {
                  store.reject(context)
                  focusInput()
                }}
              />
            </>
          )}

          {!pending && state.phase === 'edit' && state.edit !== null && (
            <>
              {!editOpen && !state.applyNote && (
                <Note tone="warn">The document changed, so these changes no longer fit.</Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {state.canApply && editOpen ? (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => {
                      store.accept(context)
                      if (store.get().phase !== 'applied') focusInput()
                    }}
                  >
                    {state.edit.rows.length === 1
                      ? 'Accept the change'
                      : `Accept all ${state.edit.rows.length} changes`}
                  </Button>
                ) : (
                  <Button
                    type="button"
                    variant="primary"
                    size="small"
                    onClick={() => store.askAgain(context)}
                  >
                    Ask again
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
                  Dismiss
                </Button>
              </div>
            </>
          )}

          {state.phase === 'slides' && state.slides && (
            <>
              <span style={{ fontSize: 13 }}>
                Agnes marked {pluralize(state.slides.breaks, 'page break')} in the document, which
                makes {state.slides.slides} slides. Accepting also switches the page to Slides.
              </span>
              {!breaksShown && !state.applyNote && (
                <Note tone="warn">The document changed, so these page breaks no longer fit.</Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              <ProposalActions
                live={state.canApply && breaksShown}
                onAccept={() => store.accept(context)}
                onAskAgain={() => store.sendSlides(context)}
                onReject={() => {
                  store.reject(context)
                  focusInput()
                }}
              />
            </>
          )}

          {state.phase === 'summary' && state.proposal !== null && (
            <>
              {!summaryOpen && !state.applyNote && (
                <Note tone="warn">The document changed, so this summary no longer fits.</Note>
              )}
              {state.applyNote && <Note tone="warn">{state.applyNote}</Note>}
              <ProposalActions
                live={state.canApply && summaryOpen}
                onAccept={() => store.accept(context)}
                onAskAgain={() => store.sendSummary(context)}
                onReject={() => {
                  store.reject(context)
                  focusInput()
                }}
              />
            </>
          )}

          {state.phase === 'applied' && state.appliedInsert && (
            <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              Added. Undo removes it.
            </span>
          )}

          {state.phase === 'applied' && state.appliedDiagram && (
            <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              Diagram added. Undo removes it.
            </span>
          )}

          {state.phase === 'applied' && state.appliedSummary && (
            <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              Summary added. Undo removes it.
            </span>
          )}

          {state.phase === 'applied' && state.appliedEdit && (
            <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              Changes applied. Undo reverts all of them at once.
            </span>
          )}

          {state.phase === 'applied' && state.appliedSlides && (
            <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
              Split into slides. Undo removes the page breaks. The page stays in Slides mode: use
              the Document / Slides toggle to switch it back.
            </span>
          )}

          {state.phase === 'applied' &&
            !state.appliedSlides &&
            !state.appliedSummary &&
            !state.appliedInsert &&
            !state.appliedEdit &&
            !state.appliedDiagram && (
              <span role="status" style={{ fontSize: 13, color: 'var(--ds-text-muted)' }}>
                Applied. Undo brings the original text back.
              </span>
            )}
        </div>
      </div>

      <div
        style={{
          ...stack,
          flex: '0 1 auto',
          minHeight: 0,
          overflowY: 'auto',
          background: 'var(--ds-surface)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, minWidth: 0 }}>
          <span
            data-testid="assistant-context"
            title={contextLine}
            style={{
              flex: '0 1 auto',
              minWidth: 0,
              fontSize: 12,
              lineHeight: '16px',
              minHeight: 16,
              color: 'var(--ds-text-muted)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {contextLine}
          </span>
          <InfoTip label="What is sent to Agnes">
            <span style={{ ...stack, gap: 6, maxWidth: 300, textAlign: 'left' }}>
              <span>
                Agnes reads the document as text with your selection. Embedded drawings and images
                are not sent.
              </span>
              <span>
                Split into slides only picks where slides start. Your text stays the same.
              </span>
              <span>You accept every change before it’s added.</span>
            </span>
          </InfoTip>
        </div>
        <div style={row}>
          {selectionChips &&
            QUICK_ACTIONS.map((item) => (
              <Button
                key={item.value}
                type="button"
                variant="secondary"
                size="small"
                disabled={pending}
                disabledReason={
                  canAsk || pending ? undefined : 'Apply or discard the current suggestion first.'
                }
                onClick={() => store.send(context, { action: item.value })}
              >
                {item.label}
              </Button>
            ))}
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
            disabled={pending}
            disabledReason={
              canSummarize
                ? undefined
                : 'Write a few paragraphs first; there is nothing to summarise yet.'
            }
            onClick={() => store.sendSummary(context)}
          >
            Add a summary at the top
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="small"
            disabled={pending}
            disabledReason={
              message.trim() || reading.ok || hasSelection
                ? undefined
                : 'Describe the diagram or select the text it should show.'
            }
            onClick={() => {
              stuck.current = true
              store.sendDiagram(context, { message })
              setMessage('')
            }}
          >
            Diagram
          </Button>
        </div>
        {!canSummarize && (
          <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
            Write something first, then ask Agnes for a summary.
          </span>
        )}
      </div>
      <ConfirmAction
        open={confirmNew}
        title="Start a new conversation?"
        body="This erases the conversation saved with your working copy. Your document is not changed."
        confirmLabel="Start a new conversation"
        busyLabel="Starting"
        tone="primary"
        busy={clearing}
        onCancel={() => {
          if (!clearing) setConfirmNew(false)
        }}
        onConfirm={() => {
          setClearing(true)
          void store.newConversation(context).then((ok) => {
            setClearing(false)
            if (ok) {
              setConfirmNew(false)
              focusInput()
            }
          })
        }}
      />
      <div style={{ flex: 'none', padding: '0 0 var(--space-5)' }}>
        <Composer
          ref={composer}
          label={label}
          placeholder={placeholder}
          value={message}
          onChange={(value) => setMessage(value.slice(0, MAX_MESSAGE_CHARS))}
          onSubmit={sendMessage}
          busy={pending}
          sendDisabled={!canAsk}
          hint={blocked ? blockedHint : undefined}
          maxRows={6}
        />
      </div>
    </div>
  )
}
