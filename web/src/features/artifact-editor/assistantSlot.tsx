import type { AnyExtension } from '@tiptap/core'
import { useRouteContext } from '@tanstack/react-router'
import { SparklesIcon } from '@keboola/design/icons'
import { useEditorState } from '@tiptap/react'
import { Button } from '@keboola/design'
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react'
import { IconButton } from '../../patterns'
import { AssistantPanel } from './assistant/AssistantPanel'
import { AssistantTarget } from './assistant/proposal'
import { commentRange, readSelection } from './assistant/selection'
import { storeFor } from './assistant/store'
import type { CommentThread } from './api'
import type { QuoteSelector } from './highlight'
import type { EditorSlotContext, PanelTab } from './slots'

export const ASSISTANT_TAB = 'agnes'

function useAssistantSettings(): { enabled: boolean; configured: boolean } {
  const settings = useRouteContext({ from: '__root__' }).bootstrap.artifacts?.editor_assistant
  return { enabled: settings?.enabled === true, configured: settings?.configured === true }
}

export function useAssistantTab(context: EditorSlotContext | null): PanelTab | null {
  const { enabled, configured } = useAssistantSettings()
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
    body: <AssistantPanel context={context} configured={configured} />,
  }
}

export function assistantExtensions(): AnyExtension[] {
  return [AssistantTarget]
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
  if (!enabled || !configured) return null
  const busy = state.phase === 'pending' || context.readiness !== 'ready'
  const needsSelection = !quote && !(selection?.ok ?? false)
  const ask = () => {
    setNote(null)
    if (quote) {
      const range = commentRange(context.editor, quote)
      if (!range.ok) {
        setNote(range.reason)
        return
      }
      store.send(context, { comment: { id: thread.id, range: { from: range.from, to: range.to } } })
    } else {
      store.send(context, { comment: { id: thread.id, range: null } })
    }
    context.openPanel(ASSISTANT_TAB)
  }
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
      <Button
        type="button"
        variant="secondary"
        size="small"
        disabled={busy || needsSelection}
        onClick={ask}
      >
        Ask Agnes to fix this
      </Button>
      {needsSelection && (
        <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          Select the passage, then Ask Agnes
        </span>
      )}
      {note && (
        <span role="status" style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
          {note}
        </span>
      )}
    </div>
  )
}
