import { Button, Tooltip } from '@keboola/design'
import {
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  MoreHorizontal,
  TriangleAlert,
} from '@keboola/design/icons'
import { Link } from '@tanstack/react-router'
import { useState, type CSSProperties, type ReactNode } from 'react'
import type { NotificationItem } from './api'
import { isHandled, rowStatus, rowStatusLabel, type CellState, type RowStatus } from './state'
import { activityAt, cappedCount, relativeTime, shortTime } from './format'
import type { InboxSearch } from './inboxSearch'
import { KindTile } from './KindTile'
import { backlogCount, isQueueKey, olderLabel, queueArea } from './kinds'
import { readToggleLabel, type RowActions } from './rowActions'
import { useRowGestures } from './useRowGestures'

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
  menuId?: string
  state: CellState
  now: Date
  actions: RowActions
  folded: ReadonlySet<string>
  onToggleGroup: (key: string) => void
  onOpen: (item: NotificationItem) => void
  onMenu: (item: NotificationItem, x: number, y: number) => void
  onLongPress: (item: NotificationItem) => void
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
const SELECTED_BAR = 'inset 2px 0 0 color-mix(in srgb, var(--ds-text-primary) 55%, transparent)'

const STATUS: Record<Exclude<RowStatus, null>, { Icon: typeof CircleCheck; color: string }> = {
  handled: { Icon: CircleCheck, color: 'var(--ds-accent-success-ink)' },
  blocked: { Icon: CircleAlert, color: 'var(--ds-accent-danger-ink)' },
  expiring: { Icon: TriangleAlert, color: 'var(--ds-accent-warn-ink)' },
}

export function contextLine(item: NotificationItem): string {
  if (isHandled(item) && item.resolution) return item.resolution
  const body = item.body?.trim()
  if (body) return body
  return item.kind === 'admin_queue' ? queueArea(item.url) : item.reason
}

function StatusMark({ item }: { item: NotificationItem }) {
  const status = rowStatus(item)
  const label = rowStatusLabel(item)
  if (!status || !label) return null
  const { Icon, color } = STATUS[status]
  return (
    <Tooltip tooltip={label} triggerAsChild>
      <span
        data-status={status}
        style={{ display: 'inline-flex', flex: '0 0 auto', color, marginLeft: 6 }}
      >
        <Icon aria-hidden size={14} strokeWidth={1.75} />
        <span className="tw:sr-only">{label}</span>
      </span>
    </Tooltip>
  )
}

export function titleStyle(isNew: boolean): CSSProperties {
  return isNew
    ? { fontWeight: 600, color: 'var(--ds-text-primary)' }
    : { fontWeight: 400, color: 'var(--ds-text-secondary)' }
}

export function detailColor(isNew: boolean): string {
  return isNew ? 'var(--ds-text-secondary)' : 'var(--ds-text-muted)'
}

function rowBackground(open: boolean, hover: boolean): string {
  if (open) return 'var(--ds-surface-sunken)'
  return hover ? 'var(--ds-surface-dim)' : 'transparent'
}

function swipeReveal(item: NotificationItem, state: CellState) {
  if (state.needsYouTab)
    return {
      label: readToggleLabel(item),
      background: 'var(--ds-accent-info-bg)',
      color: 'var(--ds-accent-info-ink)',
    }
  return {
    label: 'Delete',
    background: 'var(--ds-accent-danger-bg)',
    color: 'var(--ds-accent-danger-ink)',
  }
}

function InboxRow({
  item,
  open,
  menuOpen,
  state,
  now,
  search,
  actions,
  onOpen,
  onMenu,
  onLongPress,
  rowRef,
}: {
  item: NotificationItem
  open: boolean
  menuOpen: boolean
  state: CellState
  now: Date
  search: InboxSearch
  actions: RowActions
  onOpen: (item: NotificationItem) => void
  onMenu: (item: NotificationItem, x: number, y: number) => void
  onLongPress: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
}) {
  const [hover, setHover] = useState(false)
  const [focused, setFocused] = useState(false)
  const gestures = useRowGestures({
    enabled: state.phone,
    onLongPress: () => onLongPress(item),
    onSwipe: () => actions.swipe(item),
  })
  const isNew = state.isNew(item)
  const handled = isHandled(item)
  const at = activityAt(item)
  const absolute = new Date(at).toLocaleString()
  const showMore = !state.phone && (hover || focused || menuOpen)
  const reveal = swipeReveal(item, state)
  const sliding = gestures.offset !== 0
  return (
    <div
      data-row-wrap={item.id}
      style={{ position: 'relative', margin: '0 6px 2px', touchAction: 'pan-y' }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setFocused(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocused(false)
      }}
      onContextMenu={(event) => {
        event.preventDefault()
        if (!state.phone) onMenu(item, event.clientX, event.clientY)
      }}
      {...gestures.handlers}
    >
      {sliding && (
        <span
          aria-hidden
          data-swipe-reveal
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-end',
            padding: '0 16px',
            borderRadius: 8,
            fontSize: 13,
            fontWeight: 500,
            background: reveal.background,
            color: reveal.color,
          }}
        >
          {reveal.label}
        </span>
      )}
      <Link
        to="/inbox"
        search={{ ...search, item: item.id }}
        ref={(el) => rowRef(item.id, el)}
        data-inbox-row={item.id}
        aria-current={open ? 'true' : undefined}
        className="tw:no-underline tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
        style={{
          position: 'relative',
          display: 'grid',
          gridTemplateColumns: '28px minmax(0, 1fr)',
          minHeight: 54,
          padding: state.phone ? 12 : '8px 12px',
          borderRadius: 8,
          color: 'var(--ds-text-primary)',
          background: sliding ? 'var(--ds-surface)' : rowBackground(open, hover),
          boxShadow: open ? SELECTED_BAR : undefined,
          transform: sliding ? `translateX(${gestures.offset}px)` : undefined,
          transition: sliding ? 'none' : 'background-color 120ms, transform 120ms',
        }}
        onClick={(event) => {
          if (gestures.swallowClick(event)) return
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
          event.preventDefault()
          onOpen(item)
        }}
      >
        <KindTile
          kind={item.kind}
          targetType={item.target_type}
          size={28}
          glyph={16}
          radius={8}
          dimmed={handled}
        />
        <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0, paddingLeft: 12 }}>
          <span
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              minWidth: 0,
              paddingRight: showMore ? 24 : 0,
            }}
          >
            <span
              style={{
                flex: '1 1 auto',
                minWidth: 0,
                fontSize: 13,
                lineHeight: '18px',
                ...(state.phone ? CLAMP_TWO : ONE_LINE),
                ...titleStyle(isNew),
              }}
              title={item.title}
            >
              {isNew && <span className="tw:sr-only">Unread:</span>}
              {item.title}
            </span>
            {!showMore && <StatusMark item={item} />}
          </span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <span
              style={{
                flex: '1 1 auto',
                minWidth: 0,
                fontSize: 12,
                lineHeight: '16px',
                color: detailColor(isNew),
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
                color: detailColor(isNew),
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
      {showMore && (
        <span style={{ position: 'absolute', top: 6, right: 12 }}>
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label="More actions"
            style={{ width: 24, height: 24, color: 'var(--ds-text-muted)' }}
            onClick={(event) => {
              const box = event.currentTarget.getBoundingClientRect()
              onMenu(item, box.left, box.bottom)
            }}
          >
            <MoreHorizontal aria-hidden size={16} />
          </Button>
        </span>
      )}
    </div>
  )
}

function groupTotal(group: InboxGroup): number {
  return group.rows.length + (group.backlog ? (backlogCount(group.backlog) ?? 0) : 0)
}

function BacklogRow({
  group,
  backlog,
  open,
  search,
  state,
  now,
  onOpen,
  rowRef,
}: {
  group: InboxGroup
  backlog: NotificationItem
  open: boolean
  search: InboxSearch
  state: CellState
  now: Date
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLAnchorElement | null) => void
}) {
  const [hover, setHover] = useState(false)
  const count = backlogCount(backlog)
  const at = activityAt(backlog)
  return (
    <div style={{ margin: '0 6px 2px' }}>
      <Link
        to="/inbox"
        search={{ ...search, item: backlog.id }}
        ref={(el) => rowRef(backlog.id, el)}
        data-inbox-row={backlog.id}
        data-backlog-row
        aria-current={open ? 'true' : undefined}
        className="tw:no-underline tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
        style={{
          display: 'grid',
          gridTemplateColumns: '28px minmax(0, 1fr)',
          minHeight: 54,
          padding: state.phone ? 12 : '8px 12px',
          borderRadius: 8,
          color: 'var(--ds-text-primary)',
          background: rowBackground(open, hover),
          boxShadow: open ? SELECTED_BAR : undefined,
          transition: 'background-color 120ms',
        }}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        onClick={(event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
          event.preventDefault()
          onOpen(backlog)
        }}
      >
        <KindTile
          kind="admin_queue"
          targetType={group.key}
          size={28}
          glyph={16}
          radius={8}
          badge={count === null ? undefined : `+${cappedCount(count)}`}
        />
        <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0, paddingLeft: 12 }}>
          <span
            style={{
              fontSize: 13,
              lineHeight: '18px',
              fontWeight: 400,
              color: 'var(--ds-text-secondary)',
              ...ONE_LINE,
            }}
          >
            {olderLabel(group.key, count)}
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
              Waiting since before the Inbox
            </span>
            <time
              dateTime={at}
              style={{
                flex: '0 0 auto',
                fontSize: 12,
                lineHeight: '16px',
                color: 'var(--ds-text-muted)',
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              <span aria-hidden>{shortTime(at, now)}</span>
              <span className="tw:sr-only">{relativeTime(at, now)}</span>
            </time>
          </span>
        </span>
      </Link>
    </div>
  )
}

function GroupHeader({
  group,
  folded,
  phone,
  onToggle,
}: {
  group: InboxGroup
  folded: boolean
  phone: boolean
  onToggle: (key: string) => void
}) {
  const [hover, setHover] = useState(false)
  const [focusVisible, setFocusVisible] = useState(false)
  const total = groupTotal(group)
  const active = hover || focusVisible
  return (
    <h2
      className="tw:m-0"
      style={{
        position: 'sticky',
        top: 0,
        zIndex: 1,
        background: 'var(--ds-surface)',
        padding: folded ? 0 : '0 0 2px',
      }}
    >
      <Button
        type="button"
        variant="invisible"
        aria-expanded={!folded}
        onClick={() => onToggle(group.key)}
        onMouseEnter={() => setHover(true)}
        onMouseLeave={() => setHover(false)}
        onFocus={(event) => {
          try {
            setFocusVisible(event.currentTarget.matches(':focus-visible'))
          } catch {
            setFocusVisible(false)
          }
        }}
        onBlur={() => setFocusVisible(false)}
        className="tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-start',
          gap: 6,
          width: 'calc(100% - 12px)',
          margin: '0 6px',
          height: phone ? 32 : 28,
          padding: '0 12px',
          borderRadius: 6,
          fontSize: 12,
          lineHeight: '16px',
          fontWeight: 500,
          color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
          background: 'transparent',
          border: 'none',
        }}
      >
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            width: 16,
            height: 16,
            flex: '0 0 auto',
            color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-muted)',
          }}
        >
          {folded ? (
            <ChevronRight aria-hidden size={12} data-chevron="folded" />
          ) : (
            <ChevronDown aria-hidden size={12} data-chevron="open" />
          )}
        </span>
        {isQueueKey(group.key) && (
          <KindTile kind="admin_queue" targetType={group.key} size={16} glyph={10} radius={4} />
        )}
        <span>{group.label}</span>
        {total > 0 && (
          <span
            style={{
              fontVariantNumeric: 'tabular-nums',
              fontWeight: 400,
              color: 'var(--ds-text-muted)',
            }}
          >
            {cappedCount(total)}
          </span>
        )}
      </Button>
    </h2>
  )
}

export function InboxList({
  search,
  groups,
  openId,
  menuId,
  state,
  now,
  actions,
  folded,
  onToggleGroup,
  onOpen,
  onMenu,
  onLongPress,
  rowRef,
  footer,
}: InboxListProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', paddingTop: groups[0]?.label ? 0 : 6 }}>
      {groups.map((group, index) => {
        const isFolded = group.label !== null && folded.has(group.key)
        return (
          <section
            key={group.key}
            aria-label={group.label ?? undefined}
            style={
              group.label
                ? {
                    padding: '8px 0',
                    borderTop: index === 0 ? undefined : '1px solid var(--ds-border)',
                  }
                : undefined
            }
          >
            {group.label && (
              <GroupHeader
                group={group}
                folded={isFolded}
                phone={state.phone}
                onToggle={onToggleGroup}
              />
            )}
            {!isFolded && (
              <ul className="tw:list-none tw:p-0" style={{ margin: group.label ? '0 0 -2px' : 0 }}>
                {group.rows.map((item) => (
                  <li key={item.id}>
                    <InboxRow
                      item={item}
                      open={item.id === openId}
                      menuOpen={item.id === menuId}
                      state={state}
                      now={now}
                      search={search}
                      actions={actions}
                      onOpen={onOpen}
                      onMenu={onMenu}
                      onLongPress={onLongPress}
                      rowRef={rowRef}
                    />
                  </li>
                ))}
                {group.backlog && (
                  <li>
                    <BacklogRow
                      group={group}
                      backlog={group.backlog}
                      open={group.backlog.id === openId}
                      search={search}
                      state={state}
                      now={now}
                      onOpen={onOpen}
                      rowRef={rowRef}
                    />
                  </li>
                )}
              </ul>
            )}
          </section>
        )
      })}
      {footer}
    </div>
  )
}
