import type { Editor } from '@tiptap/core'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import {
  CommentsBody,
  useComments,
  type CommentsContext,
  type CommentsState,
} from '../artifact-viewer/CommentsPanel'
import { AskAgnesAboutComment } from './assistantSlot'
import type { EditorSlotContext } from './slots'
import type { CommentThread } from './api'
import { locateQuote, quoteHighlightKey, type QuoteSelector } from './highlight'

const SHOW_MS = 4000

function selectorOf(thread: CommentThread): QuoteSelector | null {
  const raw = thread.selector
  if (!raw || typeof raw.exact !== 'string' || !raw.exact.trim()) return null
  return {
    exact: raw.exact,
    prefix: typeof raw.prefix === 'string' ? raw.prefix : undefined,
    suffix: typeof raw.suffix === 'string' ? raw.suffix : undefined,
  }
}

function show(editor: Editor, selector: QuoteSelector): boolean {
  const found = locateQuote(editor.state.doc, selector)
  if (!found) return false
  editor.view.dispatch(editor.state.tr.setMeta(quoteHighlightKey, found))
  editor.chain().setTextSelection({ from: found.from, to: found.to }).scrollIntoView().run()
  window.setTimeout(() => {
    if (!editor.isDestroyed) editor.view.dispatch(editor.state.tr.setMeta(quoteHighlightKey, null))
  }, SHOW_MS)
  return true
}

export function useEditorComments({
  client,
  artifactId,
  editor,
  baseVersion,
  context,
  onShown,
}: {
  client: ApiClient
  artifactId: string | null
  editor: Editor | null
  baseVersion: number | null
  context: EditorSlotContext | null
  onShown: () => void
}): { ctx: CommentsContext; state: CommentsState } {
  const ctx = useMemo<CommentsContext>(
    () => ({
      api: client,
      id: artifactId ?? '',
      manage: true,
      versions: baseVersion ? [baseVersion] : [],
      head: baseVersion,
      reviewUrl: null,
      foldUrl: null,
      emptyHint: 'Comments readers leave on the published page show up here while you edit.',
      onShowPassage: (thread) => {
        const selector = selectorOf(thread)
        if (!selector || !editor) return
        if (show(editor, selector)) onShown()
        else
          toast.info(
            thread.version_number
              ? `That passage has changed since v${thread.version_number}.`
              : 'That passage has changed.',
          )
      },
      extraActions: context
        ? (thread) => <AskAgnesAboutComment context={context} thread={thread} />
        : undefined,
    }),
    [client, artifactId, editor, baseVersion, context, onShown],
  )
  const state = useComments(ctx)
  return { ctx, state }
}

export function EditorComments({ ctx, state }: { ctx: CommentsContext; state: CommentsState }) {
  return <CommentsBody ctx={ctx} state={state} />
}
