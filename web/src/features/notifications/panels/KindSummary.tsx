import { Badge } from '@keboola/design'
import type { NotificationItem } from '../api'
import { activityAt, relativeTime } from '../format'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { summaryFor } from './summaryFor'

export interface KindSummaryProps {
  item: NotificationItem
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
  unavailable?: boolean
}

export const SUMMARY_UNAVAILABLE =
  'You can’t open this page any more. You may have lost access, or it was deleted.'

export function KindSummary({
  item,
  now,
  onOpenPage,
  onMarkRead,
  unavailable = false,
}: KindSummaryProps) {
  const view = summaryFor(item)
  const handled = isHandled(item)
  const at = activityAt(item)
  const showTitle = view.headline !== item.title
  return (
    <div className="tw:flex tw:flex-col tw:gap-4" style={{ padding: '20px 24px' }}>
      <div className="tw:flex tw:flex-col tw:gap-1">
        <h2
          className="tw:m-0 tw:text-foreground"
          style={{ fontSize: 20, lineHeight: '28px', fontWeight: 600 }}
        >
          {view.headline}
        </h2>
        {showTitle && <p className="tw:text-base tw:text-foreground">{item.title}</p>}
        <p className="tw:text-sm tw:text-muted-foreground">
          {view.detail && `${view.detail} · `}
          <time dateTime={at} title={new Date(at).toLocaleString()}>
            {relativeTime(at, now)}
          </time>
        </p>
      </div>
      {handled && (
        <div>
          <Badge variant="pill" color="green-inverse">
            {item.resolution ? `Handled: ${item.resolution}` : 'Handled'}
          </Badge>
        </div>
      )}
      {unavailable ? (
        <p className="tw:text-sm tw:text-muted-foreground" data-pane-unavailable>
          {SUMMARY_UNAVAILABLE}
        </p>
      ) : (
        view.action && (
          <div>
            <PageLink
              item={item}
              href={view.action.href}
              primary={Boolean(item.needs_you) && !handled}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              {view.action.label}
            </PageLink>
          </div>
        )
      )}
      {item.reason && <p className="tw:text-xs tw:text-muted-foreground">{item.reason}</p>}
    </div>
  )
}
