import { OutcomeView, StatusMark, Timestamp } from '../../../patterns'
import type { NotificationItem } from '../api'
import { activityAt } from '../format'
import { InboxMark } from '../InboxMark'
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
        <InboxMark
          kind={item.kind}
          targetType={item.target_type}
          size={44}
          classic={{ size: 64, glyph: 28, radius: 16 }}
        />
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
          <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:justify-center tw:gap-x-2">
            <StatusMark tone="ready" label="Handled" />
            {item.resolution ? (
              <span className="tw:text-sm tw:text-muted-foreground">{item.resolution}</span>
            ) : null}
          </span>
        </div>
      ) : null}
    </OutcomeView>
  )
}
