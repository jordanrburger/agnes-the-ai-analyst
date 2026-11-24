import { Button, Link } from '@keboola/design'
import { ArrowLeft, ExternalLink } from '@keboola/design/icons'
import { useEffect } from 'react'
import { StateView } from '../../patterns'
import { SidePanel } from '../../patterns/SidePanel'
import { useConversationActive } from '../agent-conversation/host'
import { withReturn } from './citation'
import { CitationBody } from './CitationBody'
import { httpHref, readableRef } from './sources'
import type { PreviewTarget } from './sessionFiles'
import type { CitationPane } from './useCitationPane'

const DENIED = 'It is outside what you have access to.'

export const CitationPanel = ({
  pane,
  chatId,
  onOpenPreview,
}: {
  pane: CitationPane
  chatId: string | null
  onOpenPreview: (target: PreviewTarget) => void
}) => {
  const { claim, result } = pane
  const active = useConversationActive()
  useEffect(() => {
    if (!claim || !active) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      const overlay = Array.from(
        document.querySelectorAll('[role="dialog"], [role="alertdialog"], [role="menu"]'),
      ).some((node) => node.getClientRects().length > 0)
      if (!overlay) pane.close()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [claim, pane, active])

  if (!claim) return null
  const outcome = result.data
  const citation = outcome?.kind === 'found' ? outcome.citation : null
  const href = citation?.href ? withReturn(citation.href, chatId) : ''
  const source = httpHref(citation?.source_url)
  const footer =
    href || source ? (
      <div className="tw:flex tw:flex-wrap tw:gap-4">
        {href && (
          <Link href={href} target="_blank" rel="noopener">
            {citation?.href_label || 'Open the full page'}
            <ExternalLink aria-hidden size={14} />
          </Link>
        )}
        {source && (
          <Link href={source} target="_blank" rel="noopener noreferrer">
            Open in source
            <ExternalLink aria-hidden size={14} />
          </Link>
        )}
      </div>
    ) : undefined
  return (
    <SidePanel
      docked
      open
      onOpenChange={(next) => {
        if (!next) pane.close()
      }}
      title={
        citation && citation.status !== 'missing' && citation.title
          ? citation.title
          : claim.kind === 'table' || claim.kind === 'metric'
            ? readableRef(claim.ref)
            : claim.ref
      }
      subtitle={citation?.eyebrow || undefined}
      closeLabel="Close"
      bar={
        pane.canGoBack
          ? {
              buttons: (
                <Button variant="invisible" size="small" onClick={pane.back}>
                  <ArrowLeft aria-hidden size={16} />
                  Back
                </Button>
              ),
            }
          : undefined
      }
      footer={footer}
    >
      {result.isPending ? (
        <StateView state="loading" message="Loading…" />
      ) : outcome?.kind === 'denied' ? (
        <StateView
          state="blocked"
          message={
            <>
              <strong>You cannot open this</strong> {outcome.detail || DENIED}
            </>
          }
        />
      ) : citation ? (
        <CitationBody
          citation={citation}
          claim={claim}
          chatId={chatId}
          onFollow={pane.follow}
          onOpenPreview={onOpenPreview}
        />
      ) : (
        <StateView
          state="failed"
          message={
            <>
              <strong>Could not load this</strong> The request did not come back.
            </>
          }
          action={
            <Button variant="secondary" size="small" onClick={() => void result.refetch()}>
              Try again
            </Button>
          }
        />
      )}
    </SidePanel>
  )
}
