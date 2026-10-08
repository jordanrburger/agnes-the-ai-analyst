import { Badge, Button } from '@keboola/design'
import { ArrowLeftIcon, Maximize2Icon, XIcon } from '@keboola/design/icons'
import { useCallback, useEffect, useState, type MouseEvent, type ReactNode } from 'react'
import { FactList, StateView, type Fact } from '../../patterns'
import type { NotificationItem } from './api'
import { isHandled } from './state'
import { activityAt, relativeTime } from './format'
import type { PaneContent } from './paneContent'
import { kindStyle } from './kinds'
import { NativePage } from './NativePage'
import { FramedPage } from './FramedPage'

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
}

export const PANE_ID = 'inbox-pane'

function PageLink({
  item,
  href,
  primary,
  onOpenPage,
  onMarkRead,
  children,
}: {
  item: NotificationItem
  href: string
  primary: boolean
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  children: ReactNode
}) {
  const onClick = (event: MouseEvent<HTMLAnchorElement>) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) {
      onMarkRead(item)
      return
    }
    event.preventDefault()
    onOpenPage(item, href)
  }
  return (
    <Button asChild variant={primary ? 'primary' : 'outline'} size="small">
      <a href={href} onClick={onClick}>
        {children}
      </a>
    </Button>
  )
}

const PANE_STYLE = { height: '100%', minHeight: 0 } as const
const BODY_STYLE = { flex: 1, minHeight: 0, overflow: 'auto' } as const
const FRAMED_BODY_STYLE = { flex: 1, minHeight: 0, overflow: 'hidden' } as const

function Summary({
  item,
  now,
  onOpenPage,
  onMarkRead,
}: {
  item: NotificationItem
  now: Date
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
    <div className="tw:flex tw:flex-col tw:gap-4 tw:p-6">
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2 className="tw:text-xl tw:font-semibold tw:text-foreground">{item.title}</h2>
        {item.body && <p className="tw:text-sm tw:text-muted-foreground">{item.body}</p>}
      </div>
      <FactList facts={facts} />
      {item.url ? (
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
}: InboxPaneProps) {
  const nativeHref = content.kind === 'native' ? content.href : null
  const framedSrc = content.kind === 'framed' ? content.src : null
  const [current, setCurrent] = useState(nativeHref)
  useEffect(() => setCurrent(nativeHref), [nativeHref, item?.id])
  const [unavailable, setUnavailable] = useState<string | null>(null)
  const frameFailed = framedSrc !== null && unavailable === framedSrc
  const markUnavailable = useCallback(() => setUnavailable(framedSrc), [framedSrc])
  const fullHref = current ?? item?.url ?? null
  const kind = item ? kindStyle(item.kind, item.target_type) : null
  return (
    <section
      id={PANE_ID}
      tabIndex={-1}
      aria-label={item ? item.title : 'Notification'}
      data-pane="detail"
      className="tw:flex tw:flex-col"
      style={PANE_STYLE}
    >
      <div className="tw:flex tw:items-center tw:gap-2 tw:border-b tw:border-border tw:px-4 tw:py-2">
        {fullScreen && (
          <Button variant="invisible" size="small" onClick={onClose}>
            <ArrowLeftIcon className="tw:size-4" aria-hidden />
            Back
          </Button>
        )}
        {kind && !fullScreen && (
          <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-2 tw:text-xs tw:font-medium tw:uppercase tw:tracking-wide tw:text-muted-foreground">
            <kind.Icon className="tw:size-4" aria-hidden />
            {kind.label}
          </span>
        )}
        <div className="tw:ml-auto tw:flex tw:items-center tw:gap-1">
          {item && fullHref && content.kind !== 'summary' && !frameFailed && (
            <PageLink
              item={item}
              href={fullHref}
              primary={false}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Open full page
              <Maximize2Icon className="tw:size-4" aria-hidden />
            </PageLink>
          )}
          {!fullScreen && (
            <Button
              variant="invisible"
              size="icon-sm"
              aria-label="Close"
              title="Close (Esc)"
              onClick={onClose}
            >
              <XIcon className="tw:size-4" aria-hidden />
            </Button>
          )}
        </div>
      </div>
      <div style={framedSrc && !frameFailed ? FRAMED_BODY_STYLE : BODY_STYLE}>
        {!item && loading ? (
          <StateView state="loading" message="Loading the notification…" />
        ) : !item ? (
          <StateView
            state="not_found"
            message="This notification is not in your Inbox any more, or it is further down the list."
          />
        ) : nativeHref ? (
          <div className={fullScreen ? 'tw:py-4' : 'tw:p-6'}>
            <NativePage
              href={nativeHref}
              stylesheets={content.kind === 'native' ? content.stylesheets : []}
              onLocation={setCurrent}
              onLeave={onLeave}
            />
          </div>
        ) : framedSrc && !frameFailed ? (
          <FramedPage
            key={item.id}
            src={framedSrc}
            title={item.title}
            onLocation={setCurrent}
            onEscape={onClose}
            onUnavailable={markUnavailable}
          />
        ) : (
          <Summary item={item} now={now} onOpenPage={onOpenPage} onMarkRead={onMarkRead} />
        )}
      </div>
    </section>
  )
}
