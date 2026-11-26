import { Button } from '@keboola/design'
import { Copy, MessageSquare } from '@keboola/design/icons'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import { sessionFetch } from '../../api/sessionExpiry'
import { StateView } from '../../patterns'
import { AppLink } from '../../patterns/AppLink'
import { MarkedText } from '../../patterns/MarkedText'
import { SidePanel } from '../../patterns/SidePanel'
import { copyText } from '../../patterns/useCopy'
import { useConversationActive } from '../agent-conversation/host'
import type { FoundDocument } from './foundDocuments'
import type { PreviewTarget } from './sessionFiles'
import type { DocumentPane } from './useDocumentPane'

interface DocumentText {
  kind: 'text' | 'pdf' | 'image' | 'none'
  text: string | null
  reason: string | null
  offset: number
  truncated: boolean
  match?: { start: number; end: number }
}

const previewUrl = (document: FoundDocument) =>
  `/api/collections/${encodeURIComponent(document.collectionId)}/files/${encodeURIComponent(document.fileId)}/preview`

const loadText = async (document: FoundDocument): Promise<DocumentText> => {
  const query = document.passage ? `?${new URLSearchParams({ find: document.passage })}` : ''
  const response = await sessionFetch(`${previewUrl(document)}${query}`, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) throw new Error(`HTTP ${response.status}`)
  return response.json()
}

const sourceLabel = (url: string) => {
  try {
    return /(^|\.)sharepoint\.com$/i.test(new URL(url).hostname)
      ? 'Open in SharePoint'
      : 'Open in source'
  } catch {
    return 'Open in source'
  }
}

const MUTED = 'tw:m-0 tw:text-sm tw:text-muted-foreground'

const Passage = ({ data, document }: { data: DocumentText; document: FoundDocument }) => {
  const text = data.text ?? ''
  const match = data.match && data.match.end > data.match.start ? data.match : null
  const note = document.nameOnly
    ? 'This file matched by its name only, so there is no passage to highlight.'
    : document.passage && !match
      ? "Couldn't find the passage in this file's text. Showing the start."
      : null
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {note && <p className={MUTED}>{note}</p>}
      {data.offset > 0 && <p className={MUTED}>Text before this part is not shown.</p>}
      <MarkedText text={text} mark={match} />
      {data.truncated && <p className={MUTED}>The file continues after this part.</p>}
    </div>
  )
}

export const DocumentPreviewPanel = ({
  pane,
  onAsk,
  onOpenPreview,
  docked = true,
}: {
  pane: DocumentPane
  onAsk?: (document: FoundDocument) => void
  onOpenPreview: (target: PreviewTarget) => void
  docked?: boolean
}) => {
  const open = pane.document !== null
  const last = useRef(pane.document)
  if (pane.document) last.current = pane.document
  const document = docked ? pane.document : last.current
  const active = useConversationActive()
  const close = pane.close
  useEffect(() => {
    if (!open || !active || !docked) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      const overlay = Array.from(
        window.document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]'),
      ).some((node) => node.getClientRects().length > 0)
      if (!overlay) close()
    }
    window.document.addEventListener('keydown', onKey)
    return () => window.document.removeEventListener('keydown', onKey)
  }, [open, close, active, docked])
  const result = useQuery({
    queryKey: [
      'chat',
      'document-preview',
      document?.collectionId ?? '',
      document?.fileId ?? '',
      document?.passage ?? '',
    ],
    queryFn: () => (document ? loadText(document) : Promise.reject(new Error('no document'))),
    enabled: open,
    retry: false,
    staleTime: 60_000,
    meta: { errorShownInline: true },
  })
  if (!document) return null
  const data = result.data
  const whole =
    data && (data.kind === 'pdf' || data.kind === 'image')
      ? () => onOpenPreview({ previewUrl: previewUrl(document), filename: document.name })
      : null
  const url = document.url
  return (
    <SidePanel
      docked={docked}
      open={open}
      onOpenChange={(next) => {
        if (!next) pane.close()
      }}
      title={document.name}
      subtitle={document.folder || undefined}
      closeLabel="Close"
      bar={{
        buttons: (
          <>
            {url && (
              <Button
                variant="invisible"
                size="small"
                onClick={() => void copyText(url, { copied: 'Link copied' })}
              >
                <Copy aria-hidden size={14} />
                Copy link
              </Button>
            )}
            {onAsk && (
              <Button variant="invisible" size="small" onClick={() => onAsk(document)}>
                <MessageSquare aria-hidden size={14} />
                Ask about this file
              </Button>
            )}
            {whole && (
              <Button variant="invisible" size="small" onClick={whole}>
                {data?.kind === 'pdf' ? 'View PDF' : 'View image'}
              </Button>
            )}
          </>
        ),
      }}
      footer={
        url ? (
          <div className="tw:flex tw:flex-col tw:items-start tw:gap-2">
            <Button asChild variant="primary" size="small">
              <AppLink href={url} external>
                {sourceLabel(url)}
              </AppLink>
            </Button>
            <p className={MUTED}>Opens with your own access there. Nobody gets new access.</p>
          </div>
        ) : undefined
      }
    >
      {result.isPending ? (
        <StateView state="loading" message="Loading the text…" />
      ) : result.isError || !data ? (
        <StateView
          state="failed"
          message={
            <>
              <strong>Could not load this file</strong> The request did not come back.
            </>
          }
          action={
            <Button variant="secondary" size="small" onClick={() => void result.refetch()}>
              Try again
            </Button>
          }
        />
      ) : data.text ? (
        <Passage data={data} document={document} />
      ) : (
        <p className={MUTED}>{data.reason || 'There is no readable text in this file yet.'}</p>
      )}
    </SidePanel>
  )
}
