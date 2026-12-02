import { Button } from '@keboola/design'
import { ChevronDown, ChevronRight, MoreHorizontal } from '@keboola/design/icons'
import { Link, useRouter } from '@tanstack/react-router'
import { useState, type CSSProperties, type MouseEvent, type ReactNode } from 'react'
import type { NotificationItem } from './api'
import { isHandled, rowStatus, rowStatusLabel, type CellState, type RowStatus } from './state'
import {
  AppLink,
  formatExact,
  formatTimestamp,
  ListRow,
  ResolveRow,
  StatusMark,
  type StatusTone,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { agentStatus } from '../agents-list/model'
import { inboxActionLabel, type DayItem } from '../dashboard/dayModel'
import { activityAt, cappedCount } from './format'
import type { InboxSearch } from './inboxSearch'
import { backlogCount, isRolledUp, olderLabel, queueArea, rolledUpCount } from './kinds'
import { InboxMark } from './InboxMark'
import { FlagTag } from './panels/FlagTag'
import type { AgentFlag, FlagSeverity } from './panels/agentFlagModel'
import { FlagAgentMark } from './panels/FlagAgentMark'
import { KindTile as ClassicKindTile } from './KindTile'
import { useLookNext } from '../../patterns/look'
import { readToggleLabel, type RowActions } from './rowActions'
import { useRowGestures } from './useRowGestures'

export interface InboxGroup {
  key: string
  label: string | null
  rows: NotificationItem[]
  backlog?: NotificationItem
}

export interface InboxLeadGroup {
  key: string
  label: string
  rows: { key: string; node: ReactNode; href: string; open?: (replace?: boolean) => void }[]
}

export interface InboxListProps {
  search: InboxSearch
  lead?: InboxLeadGroup[]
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
  rowRef: (id: string, el: HTMLElement | null) => void
  footer?: ReactNode
  leaving?: ReadonlySet<string>
  rowAction?: (item: NotificationItem) => ReactNode
  rowBelow?: (item: NotificationItem) => ReactNode
  /** An open agent flag's severity: its row carries the tag. */
  severity?: (item: NotificationItem) => FlagSeverity | null | undefined
  /** The agent behind an open flag, drawn as its avatar in place of the generic mark. */
  flagAgent?: (item: NotificationItem) => AgentFlag['agent'] | undefined
}

const STATUS_TONE: Record<Exclude<RowStatus, null>, StatusTone> = {
  handled: 'ready',
  review: 'needs-you',
  blocked: 'failed',
  expiring: 'needs-you',
  dismissed: 'nothing-new',
}

export function contextLine(item: NotificationItem): string {
  if (isHandled(item) && item.resolution) return item.resolution
  const body = item.body?.trim()
  if (body) return body
  return item.kind === 'admin_queue' ? queueArea(item.url) : item.reason
}

function RowMark({ item, severity }: { item: NotificationItem; severity?: FlagSeverity | null }) {
  if (severity && !isHandled(item))
    return (
      <span data-status={severity}>
        <FlagTag severity={severity} />
      </span>
    )
  const status = rowStatus(item)
  const label = rowStatusLabel(item)
  if (!status || !label) return null
  return (
    <span data-status={status}>
      <StatusMark
        tone={STATUS_TONE[status]}
        label={label}
        compact={status !== 'handled' && status !== 'dismissed'}
      />
    </span>
  )
}

function RowTime({ at, now }: { at: string; now: Date }) {
  return (
    <time dateTime={at} title={formatExact(at)}>
      {formatTimestamp(at, { now, mode: 'relative' })}
    </time>
  )
}

export function useRowHref(search: InboxSearch, id: string): string {
  const router = useRouter()
  return router.buildLocation({ to: '/inbox', search: { ...search, item: id } }).href
}

const plainClick = (event: MouseEvent) =>
  !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)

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
  inline,
  actionable,
  severity,
  agent,
}: {
  item: NotificationItem
  inline?: ReactNode
  actionable: boolean
  severity?: FlagSeverity | null
  agent?: AgentFlag['agent']
  open: boolean
  menuOpen: boolean
  state: CellState
  now: Date
  search: InboxSearch
  actions: RowActions
  onOpen: (item: NotificationItem) => void
  onMenu: (item: NotificationItem, x: number, y: number) => void
  onLongPress: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLElement | null) => void
}) {
  const href = useRowHref(search, item.id)
  const gestures = useRowGestures({
    enabled: state.phone,
    onLongPress: () => onLongPress(item),
    onSwipe: () => actions.swipe(item),
  })
  const isNew = state.isNew(item)
  const reveal = swipeReveal(item, state)
  const sliding = gestures.offset !== 0
  return (
    <div
      data-row-wrap={item.id}
      style={{ position: 'relative', padding: '0 6px', touchAction: 'pan-y' }}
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
            inset: '0 6px 2px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'flex-end',
            padding: '0 16px',
            borderRadius: 'var(--ds-radius-md)',
            fontSize: 13,
            fontWeight: 500,
            background: reveal.background,
            color: reveal.color,
          }}
        >
          {reveal.label}
        </span>
      )}
      <div
        style={{
          padding: '0 12px',
          borderRadius: 'var(--ds-radius-md)',
          background: sliding ? 'var(--ds-surface)' : undefined,
          transform: sliding ? `translateX(${gestures.offset}px)` : undefined,
          transition: sliding ? 'none' : 'transform 120ms',
        }}
      >
        <ListRow
          href={href}
          ref={(el) => rowRef(item.id, el)}
          data-inbox-row={item.id}
          size="large"
          selected={open}
          muted={!isNew && !severity}
          clamp={state.phone || severity !== undefined ? 2 : 1}
          tooltip={item.title}
          mark={
            agent ? (
              <FlagAgentMark agent={agent} size={32} />
            ) : (
              <InboxMark kind={item.kind} targetType={item.target_type} dimmed={isHandled(item)} />
            )
          }
          title={
            <>
              {isNew && <span className="tw:sr-only">Unread:</span>}
              {item.title}
            </>
          }
          sub={
            severity && !isHandled(item) ? (
              // The severity leads the line under the title, so a long company name keeps its room.
              <>
                {/* The tag already says it blocks the close; the line's own copy of that (for email) goes. */}
                <FlagTag severity={severity} />{' '}
                {contextLine(item).replace(/ · Blocks the close$/, '')}
              </>
            ) : (
              contextLine(item)
            )
          }
          meta={<RowTime at={activityAt(item)} now={now} />}
          trailing={severity ? undefined : <RowMark item={item} />}
          actionReveal={actionable ? undefined : 'hover'}
          action={
            actionable && inline ? (
              inline
            ) : actionable ? (
              <Button
                type="button"
                variant="secondary"
                size="small"
                aria-label={`${inboxActionLabel(item.kind)}: ${item.title}`}
                onClick={() => onOpen(item)}
              >
                {inboxActionLabel(item.kind)}
              </Button>
            ) : state.phone ? undefined : (
              <Button
                type="button"
                variant="invisible"
                size="icon-sm"
                aria-label="More actions"
                data-state={menuOpen ? 'open' : undefined}
                onClick={(event) => {
                  const box = event.currentTarget.getBoundingClientRect()
                  onMenu(item, box.left, box.bottom)
                }}
              >
                <MoreHorizontal aria-hidden size={16} />
              </Button>
            )
          }
          onClick={(event) => {
            if (gestures.swallowClick(event)) return
            if (!plainClick(event)) return
            event.preventDefault()
            onOpen(item)
          }}
        />
      </div>
    </div>
  )
}

const AVATAR_STATE: Record<string, 'error' | 'attention' | 'working'> = {
  failed: 'error',
  'needs-you': 'attention',
  stuck: 'working',
}

function LeadMark({ item }: { item: DayItem }) {
  if (item.kind === 'agent')
    return (
      <AgentAvatar
        seed={item.agent.id}
        size={32}
        kind={item.agent.is_default ? 'default' : 'named'}
        look={item.agent.avatar}
        state={AVATAR_STATE[agentStatus(item.agent).tone]}
      />
    )
  if (item.kind === 'inbox')
    return <InboxMark kind={item.item.kind} targetType={item.item.target_type} />
  if (item.kind === 'signal') return <InboxMark kind="admin_queue" targetType={item.signal.key} />
  return null
}

export function InboxLeadRow({
  item,
  now,
  phone,
  action,
  selected,
  onOpen,
  paneHref,
}: {
  item: DayItem
  now: Date
  phone: boolean
  action?: ReactNode
  selected?: boolean
  onOpen?: () => void
  paneHref?: string
}) {
  const at = 'at' in item ? item.at : ''
  const label = `${item.action.label}: ${item.title}`
  const button = action ? (
    action
  ) : onOpen ? (
    <Button
      type="button"
      variant="secondary"
      size="small"
      aria-label={label}
      onClick={(event) => {
        event.stopPropagation()
        onOpen()
      }}
    >
      {item.action.label}
    </Button>
  ) : (
    <Button asChild variant="secondary" size="small">
      <AppLink href={item.action.href} aria-label={label}>
        {item.action.label}
      </AppLink>
    </Button>
  )
  const target = onOpen
    ? {
        href: paneHref ?? item.action.href,
        selected,
        onClick: (event: MouseEvent<HTMLAnchorElement>) => {
          if (!plainClick(event)) return
          event.preventDefault()
          onOpen()
        },
      }
    : { href: item.action.href }
  return (
    <ListRow
      size="large"
      {...target}
      mark={<LeadMark item={item} />}
      title={item.title}
      sub={item.context}
      clamp={phone ? 2 : 1}
      meta={at ? <RowTime at={at} now={now} /> : undefined}
      action={phone ? undefined : button}
    />
  )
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
const SELECTED_RING = 'inset 0 0 0 1px var(--ds-border-strong)'

export function titleStyle(isNew: boolean): CSSProperties {
  return isNew
    ? { fontWeight: 600, color: 'var(--ds-text-primary)' }
    : { fontWeight: 400, color: 'var(--ds-text-secondary)' }
}

export function detailColor(isNew: boolean): string {
  return isNew ? 'var(--ds-text-secondary)' : 'var(--ds-text-muted)'
}

function rowBackground(open: boolean, hover: boolean): string {
  if (open) return 'var(--ds-state-selected-bg)'
  return hover ? 'var(--ds-surface-dim)' : 'transparent'
}

function ClassicInboxRow({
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
  inline,
  severity,
}: {
  item: NotificationItem
  inline?: ReactNode
  severity?: FlagSeverity | null
  open: boolean
  menuOpen: boolean
  state: CellState
  now: Date
  search: InboxSearch
  actions: RowActions
  onOpen: (item: NotificationItem) => void
  onMenu: (item: NotificationItem, x: number, y: number) => void
  onLongPress: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLElement | null) => void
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
          boxShadow: open ? SELECTED_RING : undefined,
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
        <ClassicKindTile
          kind={item.kind}
          targetType={item.target_type}
          size={28}
          glyph={16}
          radius={8}
          dimmed={handled}
        />
        <span className="tw:flex tw:flex-col tw:min-w-0 tw:pl-3">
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
            {!showMore && (rowStatusLabel(item) || (severity && !isHandled(item))) ? (
              <span style={{ display: 'inline-flex', flex: '0 0 auto', marginLeft: 6 }}>
                <RowMark item={item} severity={severity} />
              </span>
            ) : null}
          </span>
          <span className="tw:flex tw:items-center tw:gap-2 tw:min-w-0">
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
              title={formatExact(at)}
              style={{
                flex: '0 0 auto',
                fontSize: 12,
                lineHeight: '16px',
                color: detailColor(isNew),
                fontVariantNumeric: 'tabular-nums',
                textAlign: 'right',
              }}
            >
              {formatTimestamp(at, { now })}
            </time>
          </span>
        </span>
      </Link>
      {inline && !state.phone && !handled && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 4, padding: '0 12px 8px 52px' }}>
          {inline}
        </div>
      )}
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

function ClassicBacklogRow({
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
  rowRef: (id: string, el: HTMLElement | null) => void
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
          boxShadow: open ? SELECTED_RING : undefined,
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
        <ClassicKindTile
          kind="admin_queue"
          targetType={group.key}
          size={28}
          glyph={16}
          radius={8}
          badge={count === null ? undefined : `+${cappedCount(count)}`}
        />
        <span className="tw:flex tw:flex-col tw:min-w-0 tw:pl-3">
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
          <span className="tw:flex tw:items-center tw:gap-2 tw:min-w-0">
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
              title={formatExact(at)}
              style={{
                flex: '0 0 auto',
                fontSize: 12,
                lineHeight: '16px',
                color: 'var(--ds-text-muted)',
                fontVariantNumeric: 'tabular-nums',
              }}
            >
              {formatTimestamp(at, { now })}
            </time>
          </span>
        </span>
      </Link>
    </div>
  )
}

function groupTotal(group: InboxGroup): number {
  const rows = group.rows.reduce(
    (total, row) => total + (isRolledUp(row) && !isHandled(row) ? (rolledUpCount(row) ?? 1) : 1),
    0,
  )
  return rows + (group.backlog ? (backlogCount(group.backlog) ?? 0) : 0)
}

function BacklogRow({
  group,
  backlog,
  open,
  search,
  now,
  onOpen,
  rowRef,
}: {
  group: InboxGroup
  backlog: NotificationItem
  open: boolean
  search: InboxSearch
  now: Date
  onOpen: (item: NotificationItem) => void
  rowRef: (id: string, el: HTMLElement | null) => void
}) {
  const href = useRowHref(search, backlog.id)
  const count = backlogCount(backlog)
  return (
    <div style={{ padding: '0 18px' }}>
      <ListRow
        href={href}
        ref={(el) => rowRef(backlog.id, el)}
        data-inbox-row={backlog.id}
        data-backlog-row=""
        size="large"
        selected={open}
        muted
        clamp={1}
        mark={
          <InboxMark
            kind="admin_queue"
            targetType={group.key}
            badge={count === null ? undefined : `+${cappedCount(count)}`}
          />
        }
        title={olderLabel(group.key, count)}
        sub="Waiting since before the Inbox"
        meta={<RowTime at={activityAt(backlog)} now={now} />}
        onClick={(event) => {
          if (!plainClick(event)) return
          event.preventDefault()
          onOpen(backlog)
        }}
      />
    </div>
  )
}

function GroupHeader({
  group,
  total,
  folded,
  phone,
  onToggle,
}: {
  group: { key: string; label: string | null }
  total: number
  folded: boolean
  phone: boolean
  onToggle: (key: string) => void
}) {
  const [hover, setHover] = useState(false)
  const [focusVisible, setFocusVisible] = useState(false)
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
  lead = [],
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
  leaving,
  rowAction,
  rowBelow,
  severity,
  flagAgent,
}: InboxListProps) {
  const lookNext = useLookNext()
  return (
    <div
      style={{
        display: 'flex',
        flexDirection: 'column',
        paddingTop: lead.length > 0 || groups[0]?.label ? 0 : 6,
      }}
    >
      {lead.map((group, index) => {
        const isFolded = folded.has(group.key)
        return (
          <section
            key={group.key}
            aria-label={group.label}
            style={{
              padding: '8px 0',
              borderTop: index === 0 ? undefined : '1px solid var(--ds-border)',
            }}
          >
            <GroupHeader
              group={group}
              total={group.rows.length}
              folded={isFolded}
              phone={state.phone}
              onToggle={onToggleGroup}
            />
            {!isFolded && (
              <ul className="tw:list-none tw:p-0" style={{ margin: '0 0 -2px' }}>
                {group.rows.map((row) => (
                  <li
                    key={row.key}
                    data-inbox-row={row.key}
                    data-inbox-lead={row.href}
                    tabIndex={-1}
                    ref={(el) => rowRef(row.key, el)}
                    style={{ padding: '0 18px' }}
                  >
                    <ResolveRow leaving={leaving?.has(row.key)}>{row.node}</ResolveRow>
                  </li>
                ))}
              </ul>
            )}
          </section>
        )
      })}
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
                    borderTop:
                      index === 0 && lead.length === 0 ? undefined : '1px solid var(--ds-border)',
                  }
                : undefined
            }
          >
            {group.label && (
              <GroupHeader
                group={group}
                total={groupTotal(group)}
                folded={isFolded}
                phone={state.phone}
                onToggle={onToggleGroup}
              />
            )}
            {!isFolded && (
              <ul className="tw:list-none tw:p-0" style={{ margin: group.label ? '0 0 -2px' : 0 }}>
                {group.rows.map((item) => {
                  const inline = rowAction?.(item)
                  return (
                    <li key={item.id}>
                      <ResolveRow leaving={leaving?.has(item.id)}>
                        {lookNext ? (
                          <InboxRow
                            item={item}
                            inline={inline}
                            actionable={
                              !state.phone &&
                              !isHandled(item) &&
                              state.needsYouTab &&
                              item.kind !== 'agent_flag'
                            }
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
                            severity={severity?.(item)}
                            agent={flagAgent?.(item)}
                          />
                        ) : (
                          <ClassicInboxRow
                            item={item}
                            inline={inline}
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
                            severity={severity?.(item)}
                          />
                        )}
                        {rowBelow?.(item)}
                      </ResolveRow>
                    </li>
                  )
                })}
                {group.backlog && (
                  <li>
                    {lookNext ? (
                      <BacklogRow
                        group={group}
                        backlog={group.backlog}
                        open={group.backlog.id === openId}
                        search={search}
                        now={now}
                        onOpen={onOpen}
                        rowRef={rowRef}
                      />
                    ) : (
                      <ClassicBacklogRow
                        group={group}
                        backlog={group.backlog}
                        open={group.backlog.id === openId}
                        search={search}
                        state={state}
                        now={now}
                        onOpen={onOpen}
                        rowRef={rowRef}
                      />
                    )}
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
