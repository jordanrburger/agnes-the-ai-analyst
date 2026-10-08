import {
  Button,
  DropdownMenu,
  Label,
  Popover,
  Select,
  Switch,
  ToggleGroup,
  Tooltip,
  type SelectItem,
} from '@keboola/design'
import { CheckCheck, MoreHorizontal, SlidersHorizontal } from '@keboola/design/icons'
import { useId, type ReactNode } from 'react'
import {
  DEFAULT_INBOX_DISPLAY,
  GROUPINGS,
  isDefaultInboxDisplay,
  ORDERINGS,
  type InboxDisplay,
} from './display'
import { cappedCount } from './format'
import type { InboxTab } from './inboxSearch'

const ORDERING_ITEMS: SelectItem[] = ORDERINGS.map((o) => ({ value: o.value, label: o.label }))
const GROUPING_ITEMS: SelectItem[] = GROUPINGS.map((g) => ({ value: g.value, label: g.label }))

export function DisplayMenu({
  display,
  onChange,
}: {
  display: InboxDisplay
  onChange: (next: InboxDisplay) => void
}) {
  const id = useId()
  const changed = !isDefaultInboxDisplay(display)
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
      <Popover.Content align="end" collisionPadding={16} className="tw:w-72 tw:p-4">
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
                items={GROUPING_ITEMS}
                value={display.grouping}
                onValueChange={(next) => {
                  const grouping = GROUPINGS.find((g) => g.value === next)?.value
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
                onClick={() => onChange(DEFAULT_INBOX_DISPLAY)}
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
}

function tabLabel(label: string, count: number) {
  return (
    <>
      {label}
      {count > 0 && <span className="tw:text-muted-foreground">{cappedCount(count)}</span>}
    </>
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
}: InboxToolbarProps) {
  return (
    <div className="tw:flex tw:flex-col tw:border-b tw:border-border">
      <div className="tw:flex tw:items-center tw:gap-1 tw:px-4 tw:py-2">
        <h1 className="tw:m-0 tw:text-base tw:font-semibold tw:text-foreground">Inbox</h1>
        <DropdownMenu>
          <DropdownMenu.Trigger asChild>
            <Button type="button" variant="invisible" size="icon-sm" aria-label="Inbox actions">
              <MoreHorizontal aria-hidden size={16} />
            </Button>
          </DropdownMenu.Trigger>
          <DropdownMenu.Content align="start">
            <DropdownMenu.Item disabled={markUpdatesBusy} onSelect={() => onMarkUpdates()}>
              <CheckCheck aria-hidden size={14} />
              Mark all updates as read
            </DropdownMenu.Item>
          </DropdownMenu.Content>
        </DropdownMenu>
        <div className="tw:ml-auto tw:flex tw:items-center tw:gap-1">
          {filter}
          <DisplayMenu display={display} onChange={onDisplay} />
        </div>
      </div>
      <div className="tw:px-4" style={{ paddingBottom: 12 }}>
        <ToggleGroup
          type="single"
          size="small"
          aria-label="Inbox sections"
          value={tab}
          onValueChange={(next) => {
            if (next === 'needs_you' || next === 'updates') onTab(next)
          }}
        >
          <ToggleGroup.Item value="needs_you">
            {tabLabel('Needs you', needsYouCount)}
          </ToggleGroup.Item>
          <ToggleGroup.Item value="updates">{tabLabel('Updates', updatesCount)}</ToggleGroup.Item>
        </ToggleGroup>
      </div>
    </div>
  )
}
