import type { Editor } from '@tiptap/core'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { toast } from '../../patterns/toast'
import {
  CommentComposer,
  CommentsBody,
  useComments,
  type CommentsContext,
  type CommentsState,
} from '../artifact-viewer/CommentsPanel'
import { artifactDetailApi, KEYS as DETAIL_KEYS } from '../artifact-detail/api'
import { AskAgnesAboutComment } from './assistantSlot'
import type { EditorSlotContext } from './slots'
import type { CommentThread } from './api'
import { locateQuote, quoteHighlightKey, type QuoteSelector } from './highlight'

const SHOW_MS = 4000

export function threadPage(thread: CommentThread): string | null {
  const page = (thread as { page_id?: string | null }).page_id
  return page && page !== 'home' ? page : null
}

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
  pages,
  pageId = null,
  onOpenPage,
}: {
  client: ApiClient
  artifactId: string | null
  editor: Editor | null
  baseVersion: number | null
  context: EditorSlotContext | null
  onShown: () => void
  pages?: Record<string, string>
  pageId?: string | null
  onOpenPage?: (pageId: string | null) => void
}): { ctx: CommentsContext; state: CommentsState } {
  const pageContext = useQuery({
    queryKey: DETAIL_KEYS.context(artifactId ?? ''),
    queryFn: () => artifactDetailApi(client).context(artifactId ?? ''),
    enabled: !!artifactId,
    staleTime: 60_000,
  })
  const imagesEnabled = !!pageContext.data?.knowledge_spaces_enabled
  const ctx = useMemo<CommentsContext>(
    () => ({
      api: client,
      id: artifactId ?? '',
      imagesEnabled,
      manage: true,
      versions: baseVersion ? [baseVersion] : [],
      head: baseVersion,
      reviewUrl: null,
      foldUrl: null,
      emptyHint: 'Comments readers leave on the published page show up here while you edit.',
      pages,
      onOpenPage: onOpenPage ? (target) => onOpenPage(target) : undefined,
      onShowPassage: (thread) => {
        const on = threadPage(thread)
        if (on !== pageId && onOpenPage) {
          onOpenPage(on)
          return
        }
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
    [
      client,
      artifactId,
      editor,
      baseVersion,
      context,
      onShown,
      pages,
      pageId,
      onOpenPage,
      imagesEnabled,
    ],
  )
  const state = useComments(ctx)
  return { ctx, state }
}

export function EditorComments({
  ctx,
  state,
  version,
  page = null,
}: {
  ctx: CommentsContext
  state: CommentsState
  version?: number | null
  page?: { id: string; title: string; version?: number | null } | null
}) {
  return (
    <CommentsBody
      ctx={ctx}
      state={state}
      composer={
        version == null ? undefined : (
          <CommentComposer
            state={state}
            head={version}
            showing={version}
            trashed={false}
            page={page}
            artifactId={ctx.id}
            imagesEnabled={ctx.imagesEnabled}
          />
        )
      }
    />
  )
}
