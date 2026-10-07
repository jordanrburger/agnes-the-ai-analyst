import { Badge, Button } from '@keboola/design'
import { ArrowLeftIcon, ExternalLinkIcon, XIcon } from '@keboola/design/icons'
import { useEffect, useState } from 'react'
import { FactList, StateView, type Fact } from '../../patterns'
import type { NotificationItem } from './api'
import { isHandled } from './columns'
import { activityAt, relativeTime } from './format'
import type { PaneContent } from './paneContent'
import { kindStyle } from './kinds'
import { NativePage } from './NativePage'

export interface InboxPaneProps {
  item: NotificationItem | undefined
  content: PaneContent
  fullScreen: boolean
  now: Date
  onClose: () => void
  onOpenPage: (item: NotificationItem, href: string) => void
  onLeave: (href: string) => void
}

const PANE_STYLE = { height: '100%', minHeight: 0 } as const
const BODY_STYLE = { flex: 1, minHeight: 0, overflow: 'auto' } as const

function Summary({
  item,
  now,
  onOpenPage,
}: {
  item: NotificationItem
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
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
          <Button
            variant={item.needs_you ? 'primary' : 'outline'}
            size="small"
            onClick={() => item.url && onOpenPage(item, item.url)}
          >
            Open page
          </Button>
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
  content,
  fullScreen,
  now,
  onClose,
  onOpenPage,
  onLeave,
}: InboxPaneProps) {
  const nativeHref = content.kind === 'native' ? content.href : null
  const [current, setCurrent] = useState(nativeHref)
  useEffect(() => setCurrent(nativeHref), [nativeHref])
  const fullHref = current ?? item?.url ?? null
  const kind = item ? kindStyle(item.kind) : null
  return (
    <section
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
          {item && fullHref && (
            <Button variant="outline" size="small" onClick={() => onOpenPage(item, fullHref)}>
              Open full page
              <ExternalLinkIcon className="tw:size-4" aria-hidden />
            </Button>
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
      <div style={BODY_STYLE}>
        {!item ? (
          <StateView
            state="not_found"
            message="This notification is not in your Inbox any more, or it is further down the list. Close it, or load more updates."
          />
        ) : nativeHref ? (
          <div className={fullScreen ? 'tw:py-4' : 'tw:p-6'}>
            <NativePage href={nativeHref} onLocation={setCurrent} onLeave={onLeave} />
          </div>
        ) : (
          <Summary item={item} now={now} onOpenPage={onOpenPage} />
        )}
      </div>
    </section>
  )
}
