import { Badge, Button, Tooltip } from '@keboola/design'
import { ChevronLeftIcon, Maximize2Icon, XIcon } from '@keboola/design/icons'
import { useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { useCallback, useEffect, useMemo, useState, type MouseEvent, type ReactNode } from 'react'
import { PaneHostContext } from '../../patterns/PaneHost'
import { FactList, StateView, type Fact } from '../../patterns'
import type { NotificationItem } from './api'
import { isHandled } from './state'
import { activityAt, relativeTime } from './format'
import type { PaneContent } from './paneContent'
import { KindTile } from './KindTile'
import { displayTitle } from './kinds'
import { NativePage } from './NativePage'
import { FramedPage } from './FramedPage'
import { PaneSkeleton } from './skeletons'

export interface InboxPaneProps {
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

function PageLink({
  item,
  href,
  primary,
  onOpenPage,
  onMarkRead,
  children,
  iconOnly = false,
}: {
  item: NotificationItem
  href: string
  primary: boolean
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  children: ReactNode
  iconOnly?: boolean
}) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      onMarkRead(item)
      return
    }
    event.preventDefault()
    onOpenPage(item, href)
  }
  if (iconOnly)
    return (
      <Tooltip tooltip="Open full page" triggerAsChild>
        <Button asChild variant="invisible" size="icon-sm" style={ICON_STYLE}>
          <a href={href} onClick={onClick} aria-label="Open full page">
            {children}
          </a>
        </Button>
      </Tooltip>
    )
  return (
    <Button asChild variant={primary ? 'primary' : 'outline'} size="small">
      <a href={href} onClick={onClick}>
        {children}
      </a>
    </Button>
  )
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

function Summary({
  item,
  now,
  onOpenPage,
  onMarkRead,
  unavailable = false,
}: {
  item: NotificationItem
  now: Date
  unavailable?: boolean
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}) {
  const handled = isHandled(item)
  const at = activityAt(item)
  const facts: Fact[] = [
    { label: 'Why you got it', value: item.reason },
    {
      label: handled ? 'Handled' : 'When',
      value: (
        <time dateTime={at} title={new Date(at).toLocaleString()}>
          {relativeTime(at, now)}
        </time>
      ),
    },
    {
      label: 'State',
      value: handled ? (
        <Badge variant="pill" color="green-inverse">
          {item.resolution ? `Handled: ${item.resolution}` : 'Handled'}
        </Badge>
      ) : item.needs_you ? (
        'Waiting on you'
      ) : (
        'Nothing to do'
      ),
    },
  ]
  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={{ padding: '20px 24px' }}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {item.title}
        </h2>
        {item.body && <p className="tw:text-sm tw:text-muted-foreground">{item.body}</p>}
      </div>
      <FactList facts={facts} />
      {unavailable ? (
        <p className="tw:text-sm tw:text-muted-foreground" data-pane-unavailable>
          You can’t open this page any more. You may have lost access, or it was deleted.
        </p>
      ) : item.url ? (
        <div>
          <PageLink
            item={item}
            href={item.url}
            primary={Boolean(item.needs_you)}
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            Open page
          </PageLink>
        </div>
      ) : (
        <p className="tw:text-sm tw:text-muted-foreground">
          This notification has no page to open.
        </p>
      )}
    </div>
  )
}

export function InboxPane({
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
  const framedSrc = content.kind === 'framed' ? content.src : null
  const [current, setCurrent] = useState(nativeHref)
  useEffect(() => setCurrent(nativeHref), [nativeHref, item?.id])
  const [unavailable, setUnavailable] = useState<string | null>(null)
  const frameFailed = framedSrc !== null && unavailable === framedSrc
  const markUnavailable = useCallback(() => setUnavailable(framedSrc), [framedSrc])
  const [loadedFrame, setLoadedFrame] = useState<string | null>(null)
  const markLoaded = useCallback(() => setLoadedFrame(framedSrc), [framedSrc])
  const fullHref = current ?? item?.url ?? null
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
          {item && fullHref && content.kind !== 'summary' && !frameFailed && !denied && (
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
            <Summary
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
          ) : (
            <Summary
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
