import { Button, Label, Popover, Select, Switch, Tooltip, type SelectItem } from '@keboola/design'
import { CheckCheck, SlidersHorizontal, Trash2 } from '@keboola/design/icons'
import { useId, useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import {
  defaultInboxDisplay,
  groupingsFor,
  isDefaultInboxDisplay,
  ORDERINGS,
  type InboxDisplay,
} from './display'
import { spaPortalContainer } from '../../patterns/spaPortalContainer'
import { useElementWidth } from '../../patterns/useElementWidth'
import { cappedCount } from './format'
import type { InboxTab } from './inboxSearch'

const ORDERING_ITEMS: SelectItem[] = ORDERINGS.map((o) => ({ value: o.value, label: o.label }))

const HEADER_GAP = 8
const ICON_SLOT = 30

const VISUALLY_HIDDEN: CSSProperties = {
  position: 'absolute',
  width: 1,
  height: 1,
  overflow: 'hidden',
  clip: 'rect(0 0 0 0)',
  whiteSpace: 'nowrap',
}

export function iconButtonStyle(phone: boolean): CSSProperties {
  return { width: phone ? 44 : 28, height: phone ? 44 : 28, color: 'var(--ds-text-muted)' }
}

export function DisplayMenu({
  tab,
  display,
  onChange,
  phone = false,
}: {
  tab: InboxTab
  display: InboxDisplay
  onChange: (next: InboxDisplay) => void
  phone?: boolean
}) {
  const id = useId()
  const changed = !isDefaultInboxDisplay(display, tab)
  const groupings = groupingsFor(tab)
  const groupingItems: SelectItem[] = groupings.map((g) => ({ value: g.value, label: g.label }))
  return (
    <Popover>
      <Tooltip tooltip={changed ? 'Display (changed)' : 'Display'} triggerAsChild>
        <Popover.Trigger asChild>
          <Button
            type="button"
            variant="invisible"
            size="icon-sm"
            aria-label={changed ? 'Display (changed)' : 'Display'}
            className="tw:relative"
            style={iconButtonStyle(phone)}
          >
            <SlidersHorizontal aria-hidden size={16} />
            {changed && (
              <span
                aria-hidden
                className="tw:absolute tw:top-1 tw:right-1 tw:size-1.5 tw:rounded-full tw:bg-primary"
              />
            )}
          </Button>
        </Popover.Trigger>
      </Tooltip>
      <Popover.Content
        align="end"
        collisionPadding={16}
        className="tw:w-72 tw:p-4"
        container={spaPortalContainer()}
        tabIndex={-1}
        style={{ outline: 'none' }}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          if (event.currentTarget instanceof HTMLElement) event.currentTarget.focus()
        }}
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id={`${id}-ordering`} className="tw:text-sm tw:text-muted-foreground">
              Ordering
            </span>
            <span className="tw:w-36">
              <Select
                aria-labelledby={`${id}-ordering`}
                sizing="small"
                items={ORDERING_ITEMS}
                value={display.ordering}
                onValueChange={(next) => {
                  const ordering = ORDERINGS.find((o) => o.value === next)?.value
                  if (ordering) onChange({ ...display, ordering })
                }}
              />
            </span>
          </div>
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <span id={`${id}-grouping`} className="tw:text-sm tw:text-muted-foreground">
              Grouping
            </span>
            <span className="tw:w-36">
              <Select
                aria-labelledby={`${id}-grouping`}
                sizing="small"
                items={groupingItems}
                value={display.grouping}
                onValueChange={(next) => {
                  const grouping = groupings.find((g) => g.value === next)?.value
                  if (grouping) onChange({ ...display, grouping })
                }}
              />
            </span>
          </div>
          <div className="tw:flex tw:items-center tw:justify-between tw:gap-3">
            <Label htmlFor={`${id}-unread`} className="tw:text-sm tw:text-muted-foreground">
              Show unread first
            </Label>
            <Switch
              id={`${id}-unread`}
              size="small"
              checked={display.unreadFirst}
              onCheckedChange={(unreadFirst) => onChange({ ...display, unreadFirst })}
            />
          </div>
          {changed && (
            <div>
              <Button
                type="button"
                variant="outline"
                size="small"
                onClick={() => onChange(defaultInboxDisplay(tab))}
              >
                Reset to default
              </Button>
            </div>
          )}
        </div>
      </Popover.Content>
    </Popover>
  )
}

export interface InboxToolbarProps {
  tab: InboxTab
  needsYouCount: number
  updatesCount: number
  onTab: (tab: InboxTab) => void
  filter: ReactNode
  display: InboxDisplay
  onDisplay: (next: InboxDisplay) => void
  markUpdatesBusy: boolean
  onMarkUpdates: () => void
  showDeleteRead: boolean
  onDeleteRead: () => void
  phone: boolean
}

function Tab({
  active,
  label,
  count,
  unread,
  onSelect,
}: {
  active: boolean
  label: string
  count: number
  unread: boolean
  onSelect: () => void
}) {
  const [hover, setHover] = useState(false)
  return (
    <Button
      type="button"
      role="tab"
      aria-selected={active}
      variant="invisible"
      size="small"
      onClick={onSelect}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      style={{
        height: 28,
        padding: '0 10px',
        borderRadius: 999,
        fontSize: 13,
        fontWeight: 500,
        gap: 0,
        color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
        background: active
          ? 'var(--ds-surface-sunken)'
          : hover
            ? 'var(--ds-surface-dim)'
            : 'transparent',
      }}
    >
      {label}
      {count > 0 && (
        <span
          style={{
            marginLeft: 6,
            fontSize: 12,
            fontVariantNumeric: 'tabular-nums',
            color: 'var(--ds-text-muted)',
          }}
        >
          {cappedCount(count)}
        </span>
      )}
      {unread && (
        <span
          data-unread-dot
          aria-hidden
          style={{
            marginLeft: 6,
            width: 5,
            height: 5,
            borderRadius: 999,
            background: 'var(--ds-primary)',
          }}
        />
      )}
    </Button>
  )
}

export function InboxToolbar({
  tab,
  needsYouCount,
  updatesCount,
  onTab,
  filter,
  display,
  onDisplay,
  markUpdatesBusy,
  onMarkUpdates,
  showDeleteRead,
  onDeleteRead,
  phone,
}: InboxToolbarProps) {
  const [row, setRow] = useState<HTMLElement | null>(null)
  const rowWidth = useElementWidth(row)
  const markAllShown = tab === 'updates' && updatesCount > 0
  const deleteReadShown = tab === 'updates' && showDeleteRead
  const titleEl = useRef<HTMLHeadingElement>(null)
  const tabsEl = useRef<HTMLDivElement>(null)
  const actionsEl = useRef<HTMLDivElement>(null)
  const titleWidth = useRef(0)
  const [hideTitle, setHideTitle] = useState(false)
  useLayoutEffect(() => {
    if (phone || !row || rowWidth === 0 || !tabsEl.current || !actionsEl.current) {
      setHideTitle(false)
      return
    }
    if (titleWidth.current === 0 && titleEl.current && !hideTitle)
      titleWidth.current = titleEl.current.getBoundingClientRect().width
    const style = getComputedStyle(row)
    const inner =
      rowWidth - (parseFloat(style.paddingLeft) || 0) - (parseFloat(style.paddingRight) || 0)
    const absentBulkButtons = (markAllShown ? 0 : 1) + (deleteReadShown ? 0 : 1)
    const needed =
      titleWidth.current +
      HEADER_GAP +
      tabsEl.current.getBoundingClientRect().width +
      HEADER_GAP +
      actionsEl.current.getBoundingClientRect().width +
      absentBulkButtons * ICON_SLOT
    setHideTitle(needed > inner)
  }, [phone, row, rowWidth, hideTitle, needsYouCount, updatesCount, markAllShown, deleteReadShown])
  const tabs = (
    <div
      ref={tabsEl}
      role="tablist"
      aria-label="Inbox sections"
      style={{ display: 'flex', gap: 2, flex: '0 0 auto', whiteSpace: 'nowrap' }}
    >
      <Tab
        active={tab === 'needs_you'}
        label="Needs you"
        count={needsYouCount}
        unread={false}
        onSelect={() => onTab('needs_you')}
      />
      <Tab
        active={tab === 'updates'}
        label="Updates"
        count={updatesCount}
        unread={updatesCount > 0}
        onSelect={() => onTab('updates')}
      />
    </div>
  )
  return (
    <div style={{ borderBottom: '1px solid var(--ds-border)' }}>
      <div
        ref={setRow}
        data-inbox-header
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          height: phone ? 52 : 48,
          padding: '0 18px',
          boxSizing: 'border-box',
        }}
      >
        <h1
          ref={titleEl}
          className="tw:m-0"
          style={{
            fontSize: 15,
            fontWeight: 600,
            color: 'var(--ds-text-primary)',
            flex: '0 0 auto',
            ...(hideTitle && !phone ? VISUALLY_HIDDEN : {}),
          }}
        >
          Inbox
        </h1>
        {!phone && tabs}
        <div
          ref={actionsEl}
          data-header-actions
          style={{
            marginLeft: 'auto',
            display: 'flex',
            alignItems: 'center',
            gap: 2,
            flex: '0 0 auto',
          }}
        >
          {markAllShown && (
            <Tooltip tooltip="Mark all as read" triggerAsChild>
              <Button
                type="button"
                variant="invisible"
                size="icon-sm"
                aria-label="Mark all as read"
                disabled={markUpdatesBusy}
                style={iconButtonStyle(phone)}
                onClick={onMarkUpdates}
              >
                <CheckCheck aria-hidden size={16} />
              </Button>
            </Tooltip>
          )}
          {deleteReadShown && (
            <Tooltip tooltip="Delete all read" triggerAsChild>
              <Button
                type="button"
                variant="invisible"
                size="icon-sm"
                aria-label="Delete all read"
                style={iconButtonStyle(phone)}
                onClick={onDeleteRead}
              >
                <Trash2 aria-hidden size={16} />
              </Button>
            </Tooltip>
          )}
          {filter}
          <DisplayMenu tab={tab} display={display} onChange={onDisplay} phone={phone} />
        </div>
      </div>
      {phone && (
        <div style={{ display: 'flex', alignItems: 'center', height: 40, padding: '0 12px' }}>
          {tabs}
        </div>
      )}
    </div>
  )
}
