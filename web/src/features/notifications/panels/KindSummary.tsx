import { Badge } from '@keboola/design'
import { OutcomeView, Timestamp } from '../../../patterns'
import type { NotificationItem } from '../api'
import { activityAt } from '../format'
import { KindTile } from '../KindTile'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { summaryFor } from './summaryFor'

export interface KindSummaryProps {
  item: NotificationItem
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

export function KindSummary({ item, now, onOpenPage, onMarkRead }: KindSummaryProps) {
  const view = summaryFor(item)
  const handled = isHandled(item)
  const at = activityAt(item)
  return (
    <OutcomeView
      mark={
        <KindTile kind={item.kind} targetType={item.target_type} size={64} glyph={28} radius={16} />
      }
      title={view.headline}
      description={
        <>
          {view.detail && `${view.detail} · `}
          <Timestamp value={at} now={now} />
        </>
      }
      actions={
        view.action ? (
          <PageLink
            item={item}
            href={view.action.href}
            primary={Boolean(item.needs_you) && !handled}
            onOpenPage={onOpenPage}
            onMarkRead={onMarkRead}
          >
            {view.action.label}
          </PageLink>
        ) : null
      }
      footnote={item.reason}
    >
      {handled ? (
        <div className="tw:flex tw:justify-center">
          <Badge variant="pill" color="green-inverse">
            {item.resolution ? `Handled: ${item.resolution}` : 'Handled'}
          </Badge>
        </div>
      ) : null}
    </OutcomeView>
  )
}
