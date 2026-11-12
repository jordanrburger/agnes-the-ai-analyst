import { Button, Tooltip } from '@keboola/design'
import { ChevronLeftIcon, Maximize2Icon, XIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { PaneHostContext, usePaneTitleTag } from '../../patterns/PaneHost'
import { StateView } from '../../patterns'
import type { ApiClient } from '../../api/client'
import type { NotificationItem } from './api'
import type { PaneContent } from './paneContent'
import { InboxMark } from './InboxMark'
import { displayTitle } from './kinds'
import { NativePage, UNAVAILABLE_TEXT } from './NativePage'
import { FramedPage } from './FramedPage'
import { PaneSkeleton } from './skeletons'
import { PageLink } from './PageLink'
import { KindPanel } from './panels/KindPanel'
import { KindSummary } from './panels/KindSummary'
import { detailsHref, detailsSrc, requestsHref } from './panels/panelFor'

export interface InboxPaneProps {
  api: ApiClient
  item: NotificationItem | undefined
  loading: boolean
  content: PaneContent
  fullScreen: boolean
  agentProfiles: boolean
  now: Date
  onClose: () => void
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  onLeave: (href: string) => void
  onChanged?: () => void
}

export const PANE_ID = 'inbox-pane'

const ICON_STYLE = { color: 'var(--ds-text-muted)' } as const
const PANE_STYLE = { height: '100%', minHeight: 0 } as const
const WRAP_STYLE = {
  position: 'relative',
  flex: 1,
  minHeight: 0,
  display: 'flex',
  flexDirection: 'column',
} as const
const HOST_STYLE = { position: 'absolute', inset: 0, pointerEvents: 'none', zIndex: 2 } as const
const BODY_STYLE = { flex: 1, minHeight: 0, overflow: 'auto' } as const
const FRAMED_BODY_STYLE = {
  flex: 1,
  minHeight: 0,
  overflow: 'hidden',
  position: 'relative',
} as const
const FRAME_SKELETON_STYLE = {
  position: 'absolute',
  inset: 0,
  background: 'var(--ds-surface)',
  zIndex: 1,
} as const

export function InboxPane({
  api,
  item,
  loading,
  content,
  fullScreen,
  agentProfiles,
  now,
  onClose,
  onOpenPage,
  onMarkRead,
  onLeave,
  onChanged,
}: InboxPaneProps) {
  const [denied, setDenied] = useState(false)
  const itemId = item?.id
  useEffect(() => setDenied(false), [itemId])
  const nativeHref = content.kind === 'native' ? content.href : null
  const [details, setDetails] = useState<{ itemId: string | undefined; artifactId: string } | null>(
    null,
  )
  useEffect(() => setDetails(null), [itemId])
  const detailsId = details && details.itemId === item?.id ? details.artifactId : null
  const setDetailsId = useCallback(
    (artifactId: string | null) =>
      setDetails(artifactId === null ? null : { itemId: item?.id, artifactId }),
    [item?.id],
  )
  const framedSrc = detailsId
    ? detailsSrc(detailsId)
    : content.kind === 'framed'
      ? content.src
      : null
  const [current, setCurrent] = useState(nativeHref)
  useEffect(() => setCurrent(nativeHref), [nativeHref, item?.id, detailsId])
  const frameKey = framedSrc !== null && itemId ? `${itemId}|${framedSrc}` : null
  const [unavailable, setUnavailable] = useState<{ key: string; confirmed: boolean } | null>(null)
  const frameFailed = frameKey !== null && unavailable?.key === frameKey
  const frameDenied = frameFailed && unavailable.confirmed
  const markUnavailable = useCallback(
    (confirmed: boolean) => {
      if (frameKey) setUnavailable({ key: frameKey, confirmed })
    },
    [frameKey],
  )
  const TitleTag = usePaneTitleTag()
  const [loadedFrame, setLoadedFrame] = useState<string | null>(null)
  const markLoaded = useCallback(() => setLoadedFrame(framedSrc), [framedSrc])
  const fullHref = current ?? (detailsId ? detailsHref(detailsId) : (item?.url ?? null))
  const hasFullPage = content.kind !== 'summary' && (content.kind !== 'panel' || detailsId !== null)
  const [hostElement, setHostElement] = useState<HTMLElement | null>(null)
  const host = useMemo(() => ({ element: hostElement }), [hostElement])
  return (
    <section
      id={PANE_ID}
      tabIndex={-1}
      aria-label={item ? displayTitle(item) : 'Notification'}
      data-pane="detail"
      className="tw:flex tw:flex-col"
      style={PANE_STYLE}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          height: fullScreen ? 52 : 48,
          flex: '0 0 auto',
          padding: fullScreen ? '0 8px' : '0 16px',
          borderBottom: '1px solid var(--ds-border)',
          boxSizing: 'border-box',
        }}
      >
        {fullScreen && (
          <Button
            variant="invisible"
            size="icon-sm"
            aria-label="Back"
            style={{ width: 44, height: 44, ...ICON_STYLE }}
            onClick={onClose}
          >
            <ChevronLeftIcon aria-hidden size={20} />
          </Button>
        )}
        {detailsId && (
          <Button variant="invisible" size="small" onClick={() => setDetailsId(null)}>
            Back
          </Button>
        )}
        {item && (
          <InboxMark
            kind={item.kind}
            targetType={item.target_type}
            size={20}
            classic={{ size: 20, glyph: 12, radius: 6 }}
          />
        )}
        {item && (
          <TitleTag
            title={displayTitle(item)}
            style={{
              flex: '1 1 auto',
              minWidth: 0,
              margin: 0,
              fontSize: 14,
              lineHeight: 'inherit',
              letterSpacing: 'inherit',
              fontFamily: 'inherit',
              fontWeight: 500,
              color: 'var(--ds-text-primary)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {displayTitle(item)}
          </TitleTag>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 4 }}>
          {item && content.kind === 'panel' && content.panel.name === 'share_request' && (
            <PageLink
              item={item}
              href={requestsHref(content.panel.requestId)}
              primary={false}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Open in Requests ↗
            </PageLink>
          )}
          {item && fullHref && hasFullPage && !frameDenied && !denied && (
            <PageLink
              item={item}
              href={fullHref}
              primary={false}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
              iconOnly
            >
              <Maximize2Icon aria-hidden size={16} />
            </PageLink>
          )}
          {!fullScreen && (
            <Tooltip tooltip="Close · Esc" triggerAsChild>
              <Button
                variant="invisible"
                size="icon-sm"
                aria-label="Close"
                style={ICON_STYLE}
                onClick={onClose}
              >
                <XIcon aria-hidden size={16} />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>
      <div style={WRAP_STYLE}>
        <div style={framedSrc && !frameFailed ? FRAMED_BODY_STYLE : BODY_STYLE}>
          {!item && loading ? (
            <PaneSkeleton />
          ) : !item ? (
            <StateView
              state="not_found"
              message="This notification is not in your Inbox any more, or it is further down the list."
            />
          ) : nativeHref ? (
            <div style={{ padding: fullScreen ? '16px 0' : '20px 24px' }}>
              <PaneHostContext.Provider value={host}>
                <NativePage
                  href={nativeHref}
                  stylesheets={content.kind === 'native' ? content.stylesheets : []}
                  onLocation={setCurrent}
                  onLeave={onLeave}
                  onUnavailable={setDenied}
                />
              </PaneHostContext.Provider>
            </div>
          ) : framedSrc && !frameFailed ? (
            <>
              {loadedFrame !== framedSrc && (
                <div style={FRAME_SKELETON_STYLE}>
                  <PaneSkeleton />
                </div>
              )}
              <FramedPage
                key={item.id}
                src={framedSrc}
                title={item.title}
                onLocation={setCurrent}
                onEscape={onClose}
                onUnavailable={markUnavailable}
                onLoaded={markLoaded}
                onChanged={onChanged}
              />
            </>
          ) : frameFailed ? (
            <div style={{ padding: fullScreen ? '16px 0' : '20px 24px' }}>
              <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" data-pane-unavailable>
                {UNAVAILABLE_TEXT}
              </p>
            </div>
          ) : content.kind === 'panel' && !detailsId ? (
            <KindPanel
              api={api}
              item={item}
              panel={content.panel}
              agentProfiles={agentProfiles}
              now={now}
              onMarkRead={onMarkRead}
              onViewDetails={setDetailsId}
              onOpenPage={onOpenPage}
              onLeave={onLeave}
            />
          ) : (
            <KindSummary item={item} now={now} onOpenPage={onOpenPage} onMarkRead={onMarkRead} />
          )}
        </div>
        <div ref={setHostElement} data-pane-host style={HOST_STYLE} />
      </div>
    </section>
  )
}
