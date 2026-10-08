import { Button } from '@keboola/design'
import { CircleAlert, CircleCheck, TriangleAlert } from '@keboola/design/icons'
import { Link } from '@tanstack/react-router'
import { useState, type CSSProperties, type ReactNode } from 'react'
import type { NotificationItem } from './api'
import { isHandled, rowStatus, type CellState, type RowStatus } from './state'
import { activityAt, cappedCount, relativeTime, shortTime } from './format'
import type { InboxSearch } from './inboxSearch'
import { KindTile } from './KindTile'
import { queueArea } from './kinds'

export interface InboxGroup {
  key: string
  label: string | null
  rows: NotificationItem[]
  backlog?: NotificationItem
}

export interface InboxListProps {
  search: InboxSearch
  groups: InboxGroup[]
  openId: string | undefined
  state: CellState
  now: Date
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
  footer?: ReactNode
}

const ONE_LINE: CSSProperties = {
  overflow: 'hidden',
  textOverflow: 'ellipsis',
  whiteSpace: 'nowrap',
}
const CLAMP_TWO: CSSProperties = {
  display: '-webkit-box',
  WebkitLineClamp: 2,
  WebkitBoxOrient: 'vertical',
  overflow: 'hidden',
}
const DOT: CSSProperties = {
  width: 6,
  height: 6,
  borderRadius: 999,
  background: 'var(--ds-primary)',
}
const SELECTED_BAR = 'inset 2px 0 0 color-mix(in srgb, var(--ds-text-primary) 55%, transparent)'

const STATUS: Record<
  Exclude<RowStatus, null>,
  { Icon: typeof CircleCheck; label: string; color: string }
> = {
  handled: { Icon: CircleCheck, label: 'Handled', color: 'var(--ds-accent-success-ink)' },
  blocked: { Icon: CircleAlert, label: 'Needs attention', color: 'var(--ds-accent-danger-ink)' },
  expiring: { Icon: TriangleAlert, label: 'Expiring', color: 'var(--ds-accent-warn-ink)' },
}

export function contextLine(item: NotificationItem): string {
  if (isHandled(item) && item.resolution) return item.resolution
  const body = item.body?.trim()
  if (body) return body
  return item.kind === 'admin_queue' ? queueArea(item.url) : item.reason
}

function StatusMark({ item }: { item: NotificationItem }) {
  const status = rowStatus(item)
  if (!status) return null
  const { Icon, label, color } = STATUS[status]
  return (
    <span
      title={label}
      data-status={status}
      style={{ display: 'inline-flex', flex: '0 0 auto', color, marginLeft: 6 }}
    >
      <Icon aria-hidden size={14} strokeWidth={1.75} />
      <span className="tw:sr-only">{label}</span>
    </span>
  )
}

function titleStyle(item: NotificationItem, isNew: boolean, needsYouTab: boolean): CSSProperties {
  if (isHandled(item) && !isNew) return { fontWeight: 400, color: 'var(--ds-text-muted)' }
  if (isNew || needsYouTab) return { fontWeight: 500, color: 'var(--ds-text-primary)' }
  return { fontWeight: 400, color: 'var(--ds-text-secondary)' }
}

function InboxRow({
  item,
  open,
  state,
  now,
  search,
  onOpen,
  rowRef,
}: {
  item: NotificationItem
  open: boolean
  state: CellState
  now: Date
  search: InboxSearch
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
}) {
  const [hover, setHover] = useState(false)
  const isNew = state.isNew(item)
  const handled = isHandled(item)
  const at = activityAt(item)
  const absolute = new Date(at).toLocaleString()
  return (
    <Link
      to="/inbox"
      search={{ ...search, item: item.id }}
      ref={(el) => rowRef(item.id, el)}
      data-inbox-row={item.id}
      aria-current={open ? 'true' : undefined}
      className="tw:no-underline tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
      style={{
        display: 'grid',
        gridTemplateColumns: '12px 28px minmax(0, 1fr)',
        margin: '0 6px 2px',
        minHeight: 54,
        padding: state.phone ? 12 : '8px 12px 8px 6px',
        borderRadius: 8,
        color: 'var(--ds-text-primary)',
        background: open
          ? 'var(--ds-surface-sunken)'
          : hover
            ? 'var(--ds-surface-dim)'
            : 'transparent',
        boxShadow: open ? SELECTED_BAR : undefined,
        transition: 'background-color 120ms',
      }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onClick={(event) => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
        event.preventDefault()
        onOpen(item)
      }}
    >
      <span style={{ alignSelf: 'start', paddingTop: 6 }}>
        {isNew && <span style={{ ...DOT, display: 'block' }} aria-hidden data-new-dot />}
        {isNew && <span className="tw:sr-only">Unread:</span>}
      </span>
      <KindTile
        kind={item.kind}
        targetType={item.target_type}
        size={28}
        glyph={16}
        radius={8}
        dimmed={handled}
      />
      <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0, paddingLeft: 12 }}>
        <span style={{ display: 'flex', alignItems: 'flex-start', minWidth: 0 }}>
          <span
            style={{
              flex: '1 1 auto',
              minWidth: 0,
              fontSize: 13,
              lineHeight: '18px',
              ...(state.phone ? CLAMP_TWO : ONE_LINE),
              ...titleStyle(item, isNew, state.needsYouTab),
            }}
            title={item.title}
          >
            {item.title}
          </span>
          <StatusMark item={item} />
        </span>
        <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <span
            style={{
              flex: '1 1 auto',
              minWidth: 0,
              fontSize: 12,
              lineHeight: '16px',
              color: 'var(--ds-text-muted)',
              ...ONE_LINE,
            }}
          >
            {contextLine(item)}
          </span>
          <time
            dateTime={at}
            title={absolute}
            style={{
              flex: '0 0 auto',
              fontSize: 12,
              lineHeight: '16px',
              color: 'var(--ds-text-muted)',
              fontVariantNumeric: 'tabular-nums',
              textAlign: 'right',
            }}
          >
            <span aria-hidden>{shortTime(at, now)}</span>
            <span className="tw:sr-only">{relativeTime(at, now)}</span>
          </time>
        </span>
      </span>
    </Link>
  )
}

function backlogCount(item: NotificationItem): number | null {
  const match = /^\d+/.exec(item.title)
  return match ? Number(match[0]) : null
}

function GroupHeader({
  group,
  onOpen,
}: {
  group: InboxGroup
  onOpen: (item: NotificationItem) => void
}) {
  const backlog = group.backlog
  const before = backlog ? backlogCount(backlog) : null
  const link = backlog
    ? `${group.rows.length > 0 ? '+' : ''}${before === null ? '' : `${cappedCount(before)} `}from before the Inbox`
    : null
  return (
    <h2
      className="tw:m-0"
      style={{
        display: 'flex',
        alignItems: 'baseline',
        gap: 6,
        padding: '14px 18px 6px 36px',
        fontSize: 12,
        lineHeight: '16px',
        fontWeight: 500,
        color: 'var(--ds-text-muted)',
      }}
    >
      <span>{group.label}</span>
      {group.rows.length > 0 && (
        <span style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 400 }}>
          {cappedCount(group.rows.length)}
        </span>
      )}
      {backlog && link && (
        <span style={{ marginLeft: 'auto' }}>
          <Button
            variant="invisible"
            size="small"
            style={{ height: 'auto', padding: 0, fontSize: 12, fontWeight: 400 }}
            onClick={() => onOpen(backlog)}
          >
            {link}
          </Button>
        </span>
      )}
    </h2>
  )
}

export function InboxList({
  search,
  groups,
  openId,
  state,
  now,
  onOpen,
  rowRef,
  footer,
}: InboxListProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column' }}>
      {groups.map((group) => (
        <section key={group.key} aria-label={group.label ?? undefined}>
          {group.label && <GroupHeader group={group} onOpen={onOpen} />}
          <ul className="tw:m-0 tw:list-none tw:p-0">
            {group.rows.map((item) => (
              <li key={item.id}>
                <InboxRow
                  item={item}
                  open={item.id === openId}
                  state={state}
                  now={now}
                  search={search}
                  onOpen={onOpen}
                  rowRef={rowRef}
                />
              </li>
            ))}
          </ul>
        </section>
      ))}
      {footer}
    </div>
  )
}
