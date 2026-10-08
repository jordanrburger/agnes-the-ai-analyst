import { Button, Tooltip } from '@keboola/design'
import { ChevronLeftIcon, Maximize2Icon, XIcon } from '@keboola/design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { PaneHostContext } from '../../patterns/PaneHost'
import { StateView } from '../../patterns'
import type { ApiClient } from '../../api/client'
import type { NotificationItem } from './api'
import type { PaneContent } from './paneContent'
import { KindTile } from './KindTile'
import { displayTitle } from './kinds'
import { NativePage } from './NativePage'
import { FramedPage } from './FramedPage'
import { PaneSkeleton } from './skeletons'
import { PageLink } from './PageLink'
import { KindPanel } from './panels/KindPanel'
import { KindSummary } from './panels/KindSummary'
import { detailsHref, detailsSrc } from './panels/panelFor'

export interface InboxPaneProps {
  api: ApiClient
  item: NotificationItem | undefined
  loading: boolean
  content: PaneContent
  fullScreen: boolean
  now: Date
  onClose: () => void
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  onLeave: (href: string) => void
  onChanged?: () => void
}

export const PANE_ID = 'inbox-pane'

function nativeHrefForGuard(content: PaneContent): boolean {
  return content.kind === 'native'
}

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
  now,
  onClose,
  onOpenPage,
  onMarkRead,
  onLeave,
  onChanged,
}: InboxPaneProps) {
  const queryClient = useQueryClient()
  const [denied, setDenied] = useState(false)
  const itemId = item?.id
  useEffect(() => setDenied(false), [itemId])
  useEffect(() => {
    if (!nativeHrefForGuard(content)) return
    return queryClient.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' || event.action.type !== 'error') return
      if (event.query.queryKey[0] === 'notifications') return
      const error = event.action.error
      if (error instanceof ApiError && (error.status === 403 || error.status === 404))
        setDenied(true)
    })
  }, [queryClient, content])
  const nativeHref = content.kind === 'native' ? content.href : null
  const [detailsId, setDetailsId] = useState<string | null>(null)
  useEffect(() => setDetailsId(null), [item?.id])
  const framedSrc = detailsId
    ? detailsSrc(detailsId)
    : content.kind === 'framed'
      ? content.src
      : null
  const [current, setCurrent] = useState(nativeHref)
  useEffect(() => setCurrent(nativeHref), [nativeHref, item?.id, detailsId])
  const [unavailable, setUnavailable] = useState<string | null>(null)
  const frameFailed = framedSrc !== null && unavailable === framedSrc
  const markUnavailable = useCallback(() => setUnavailable(framedSrc), [framedSrc])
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
          <KindTile
            kind={item.kind}
            targetType={item.target_type}
            size={20}
            glyph={12}
            radius={6}
          />
        )}
        {item && (
          <span
            title={displayTitle(item)}
            style={{
              flex: '1 1 auto',
              minWidth: 0,
              fontSize: 14,
              fontWeight: 500,
              color: 'var(--ds-text-primary)',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {displayTitle(item)}
          </span>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 4 }}>
          {item && fullHref && hasFullPage && !frameFailed && !denied && (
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
          ) : denied ? (
            <KindSummary
              item={item}
              now={now}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
              unavailable
            />
          ) : nativeHref ? (
            <div style={{ padding: fullScreen ? '16px 0' : '20px 24px' }}>
              <PaneHostContext.Provider value={host}>
                <NativePage
                  href={nativeHref}
                  stylesheets={content.kind === 'native' ? content.stylesheets : []}
                  onLocation={setCurrent}
                  onLeave={onLeave}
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
          ) : content.kind === 'panel' && !detailsId ? (
            <KindPanel
              api={api}
              item={item}
              panel={content.panel}
              now={now}
              onMarkRead={onMarkRead}
              onViewDetails={setDetailsId}
            />
          ) : (
            <KindSummary
              item={item}
              now={now}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
              unavailable={frameFailed}
            />
          )}
        </div>
        <div ref={setHostElement} data-pane-host style={HOST_STYLE} />
      </div>
    </section>
  )
}
