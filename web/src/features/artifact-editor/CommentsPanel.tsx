import type { Editor } from '@tiptap/core'
import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { StateView } from '../../patterns'
import { KEYS, type CommentThread, type EditorApi } from './api'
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

export function CommentsPanel({
  api,
  artifactId,
  editor,
  baseVersion,
  onClose,
}: {
  api: EditorApi
  artifactId: string
  editor: Editor
  baseVersion: number | null
  onClose: () => void
}) {
  const comments = useQuery({
    queryKey: KEYS.comments(artifactId),
    queryFn: () => api.openComments(artifactId),
    refetchOnWindowFocus: true,
  })
  const threads = useMemo(() => comments.data?.data ?? [], [comments.data])
  const whole = threads.filter((thread) => thread.kind === 'document' || !selectorOf(thread))
  const passages = threads.filter((thread) => thread.kind !== 'document' && selectorOf(thread))
  const [missing, setMissing] = useState<ReadonlySet<string>>(new Set())

  const open = (thread: CommentThread) => {
    const selector = selectorOf(thread)
    if (!selector) return
    if (!show(editor, selector)) {
      setMissing((previous) => new Set(previous).add(thread.id))
    }
  }

  return (
    <aside
      aria-label="Comments"
      style={{
        display: 'flex',
        flexDirection: 'column',
        minHeight: 0,
        height: '100%',
        borderLeft: '1px solid var(--ds-border)',
        background: 'var(--ds-surface)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '12px 16px',
          borderBottom: '1px solid var(--ds-border)',
        }}
      >
        <strong>Open comments</strong>
        <Button type="button" variant="invisible" size="small" onClick={onClose}>
          Hide
        </Button>
      </div>
      <div
        style={{ overflowY: 'auto', padding: 12, display: 'flex', flexDirection: 'column', gap: 8 }}
      >
        {comments.isPending && <StateView state="loading" message="Loading comments" />}
        {comments.isError && (
          <StateView
            state="failed"
            message="Comments did not load."
            action={
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() => void comments.refetch()}
              >
                Try again
              </Button>
            }
          />
        )}
        {comments.isSuccess && threads.length === 0 && (
          <StateView state="empty" message="No open comments." />
        )}
        {[...whole, ...passages].map((thread) => {
          const selector = selectorOf(thread)
          const gone = missing.has(thread.id)
          return (
            <div
              key={thread.id}
              style={{
                border: '1px solid var(--ds-border)',
                borderRadius: 'var(--ds-radius-md)',
                padding: 10,
                display: 'flex',
                flexDirection: 'column',
                gap: 6,
              }}
            >
              <span style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
                {thread.author_name ?? 'Someone'}
                {selector ? '' : ' on the whole document'}
              </span>
              {selector && (
                <blockquote
                  style={{
                    margin: 0,
                    paddingLeft: 8,
                    borderLeft: '2px solid var(--ds-border-strong)',
                    color: 'var(--ds-text-secondary)',
                    fontSize: 13,
                  }}
                >
                  {selector.exact}
                </blockquote>
              )}
              <span style={{ fontSize: 14 }}>{thread.body}</span>
              {selector && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => open(thread)}
                  >
                    Show in text
                  </Button>
                  {gone && (
                    <span role="status" style={{ fontSize: 12, color: 'var(--ds-text-muted)' }}>
                      {baseVersion
                        ? `Text changed since v${thread.version_number ?? baseVersion}`
                        : 'Text changed'}
                    </span>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </div>
    </aside>
  )
}
