import {
  Button,
  DropdownMenu,
  Label,
  Popover,
  Select,
  Switch,
  Tooltip,
  type SelectItem,
} from '@keboola/design'
import { CheckCheck, MoreHorizontal, SlidersHorizontal, Trash2 } from '@keboola/design/icons'
import { useId, type ReactNode } from 'react'
import {
  defaultInboxDisplay,
  groupingsFor,
  isDefaultInboxDisplay,
  ORDERINGS,
  type InboxDisplay,
} from './display'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { spaPortalContainer } from '../../patterns/spaPortalContainer'
import type { InboxTab } from './inboxSearch'

const ORDERING_ITEMS: SelectItem[] = ORDERINGS.map((o) => ({ value: o.value, label: o.label }))

export function DisplayMenu({
  tab,
  display,
  onChange,
}: {
  tab: InboxTab
  display: InboxDisplay
  onChange: (next: InboxDisplay) => void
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
                variant="secondary"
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
  const markAllShown = tab === 'updates' && updatesCount > 0
  const deleteReadShown = tab === 'updates' && showDeleteRead
  const menu =
    markAllShown || deleteReadShown ? (
      <DropdownMenu>
        <Tooltip tooltip="Inbox actions" triggerAsChild>
          <DropdownMenu.Trigger asChild>
            <Button type="button" variant="invisible" size="icon-sm" aria-label="Inbox actions">
              <MoreHorizontal aria-hidden size={16} />
            </Button>
          </DropdownMenu.Trigger>
        </Tooltip>
        <DropdownMenu.Content align="start" container={spaPortalContainer()}>
          {markAllShown && (
            <DropdownMenu.Item disabled={markUpdatesBusy} onSelect={onMarkUpdates}>
              <CheckCheck aria-hidden size={14} />
              Mark all as read
            </DropdownMenu.Item>
          )}
          {markAllShown && deleteReadShown && <DropdownMenu.Separator />}
          {deleteReadShown && (
            <DropdownMenu.Item onSelect={onDeleteRead}>
              <Trash2 aria-hidden size={14} />
              Delete all read
            </DropdownMenu.Item>
          )}
        </DropdownMenu.Content>
      </DropdownMenu>
    ) : null
  return (
    <ListPaneHeader
      title="Inbox"
      phone={phone}
      menu={menu}
      actions={
        <>
          {filter}
          <DisplayMenu tab={tab} display={display} onChange={onDisplay} />
        </>
      }
      tabs={{
        label: 'Inbox sections',
        value: tab,
        onChange: (v) => onTab(v as InboxTab),
        items: [
          { value: 'needs_you', label: 'Needs you', count: needsYouCount },
          { value: 'updates', label: 'Updates', count: updatesCount, unread: updatesCount > 0 },
        ],
      }}
    />
  )
}
