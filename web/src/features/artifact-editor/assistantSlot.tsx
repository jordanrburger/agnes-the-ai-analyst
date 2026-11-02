import type { AnyExtension } from '@tiptap/core'
import { useRouteContext } from '@tanstack/react-router'
import { SparklesIcon } from '@keboola/design/icons'
import { useEditorState } from '@tiptap/react'
import { Button } from '@keboola/design'
import { useEffect, useId, useState, useSyncExternalStore, type ReactNode } from 'react'
import { IconButton, Note } from '../../patterns'
import { AssistantPanel } from './assistant/AssistantPanel'
import { EditPreview } from './assistant/editPreview'
import { AssistantTarget } from './assistant/proposal'
import { commentTarget, readSelection } from './assistant/selection'
import { DiagramAnchor } from './assistant/diagram'
import { SlideBreaks } from './assistant/slides'
import { SummaryPreview } from './assistant/summary'
import { storeFor } from './assistant/store'
import { setDocumentCharLimit } from './assistant/summary'
import type { CommentThread } from './api'
import type { QuoteSelector } from './highlight'
import type { EditorSlotContext, PanelTab } from './slots'

export const ASSISTANT_TAB = 'agnes'

function useAssistantSettings(): { enabled: boolean; configured: boolean } {
  const settings = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
  return {
    enabled: settings?.enabled === true,
    configured: settings?.configured === true,
  }
}

function useDocumentLimit(): void {
  const limit = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
    ?.max_document_chars
  useEffect(() => {
    if (limit != null) setDocumentCharLimit(limit)
  }, [limit])
}

export function useAssistantTab(context: EditorSlotContext | null): PanelTab | null {
  const { enabled, configured } = useAssistantSettings()
  useDocumentLimit()
  const editor = context?.editor ?? null
  const subscribe = context?.onInvalidate
  useEffect(() => {
    if (!enabled || !editor || !subscribe) return undefined
    return subscribe(() =>
      storeFor(editor).drop(
        editor,
        'The document was restored, rebased or reloaded, so the proposal was dropped. Select the text and ask again.',
      ),
    )
  }, [enabled, editor, subscribe])
  if (!enabled || !context) return null
  return {
    value: ASSISTANT_TAB,
    label: 'Agnes',
    title: 'Ask Agnes',
    fill: true,
    body: <AssistantPanel context={context} configured={configured} />,
  }
}

export function refreshAssistantChat(context: EditorSlotContext | null): void {
  if (context) storeFor(context.editor).afterPublish(context)
}

export function assistantExtensions(): AnyExtension[] {
  return [AssistantTarget, SlideBreaks, SummaryPreview, EditPreview, DiagramAnchor]
}

export function AssistantBubbleAction({ context }: { context: EditorSlotContext }): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  if (!enabled || !configured) return null
  return (
    <IconButton
      label="Ask Agnes"
      variant="invisible"
      size="icon-sm"
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => context.openPanel(ASSISTANT_TAB)}
    >
      <SparklesIcon aria-hidden size={16} />
    </IconButton>
  )
}

const SELECT_FIRST = 'Select the passage first, then ask Agnes to fix this'

function quoteOf(thread: CommentThread): QuoteSelector | null {
  const raw = thread.selector
  if (!raw || typeof raw.exact !== 'string' || !raw.exact.trim()) return null
  return {
    exact: raw.exact,
    prefix: typeof raw.prefix === 'string' ? raw.prefix : undefined,
    suffix: typeof raw.suffix === 'string' ? raw.suffix : undefined,
  }
}

export function AskAgnesAboutComment({
  context,
  thread,
}: {
  context: EditorSlotContext
  thread: CommentThread
}): ReactNode {
  const { enabled, configured } = useAssistantSettings()
  const store = storeFor(context.editor)
  const state = useSyncExternalStore(store.subscribe, store.get)
  const quote = thread.kind === 'document' ? null : quoteOf(thread)
  const selection = useEditorState({
    editor: context.editor,
    selector: ({ editor }) => (quote ? null : readSelection(editor)),
  })
  const [note, setNote] = useState<string | null>(null)
  const hintId = useId()
  if (!enabled || !configured) return null
  const busy = state.phase === 'pending' || context.readiness !== 'ready'
  const needsSelection = !quote && !(selection?.ok ?? false)
  const ask = () => {
    setNote(null)
    const target = commentTarget(context.editor, quote)
    if (!target.ok) {
      setNote(`${target.reason} ${SELECT_FIRST}.`)
      return
    }
    store.send(context, { comment: { id: thread.id, range: target.range } })
    context.openPanel(ASSISTANT_TAB)
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <Button
        type="button"
        variant="invisible"
        size="small"
        disabled={busy}
        disabledReason={needsSelection ? SELECT_FIRST : undefined}
        aria-describedby={needsSelection || note ? hintId : undefined}
        onClick={ask}
      >
        <SparklesIcon aria-hidden size={14} />
        Ask Agnes to fix this
      </Button>
      {needsSelection && (
        <span id={hintId} style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          {SELECT_FIRST}
        </span>
      )}
      {note && (
        <Note tone="warn" id={hintId}>
          {note}
        </Note>
      )}
    </div>
  )
}
