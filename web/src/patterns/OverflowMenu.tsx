import { DropdownMenu } from '@keboola/design'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'
import { Fragment, useId, useRef, useState, type ReactNode } from 'react'

export interface OverflowMenuItem {
  label: string
  description?: string
  icon?: ReactNode
  heading?: string
  href?: string
  onSelect?: () => void
  danger?: boolean
  disabled?: boolean
  disabledReason?: string
  external?: boolean
  separator?: boolean
  keepFocus?: boolean
  items?: OverflowMenuItem[]
}

export interface OverflowMenuProps {
  label: string
  tooltip?: string
  items: OverflowMenuItem[]
  variant?: 'secondary' | 'invisible'
  trigger?: ReactNode
  align?: 'start' | 'end'
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

function described(items: readonly OverflowMenuItem[], base?: string): string | undefined {
  const width = items.some((item) => item.description) ? 'pattern-menu--described' : undefined
  return [base, width].filter(Boolean).join(' ') || undefined
}

function lineOf(item: OverflowMenuItem): { reason: boolean; text: string } | undefined {
  const reason = item.disabled ? item.disabledReason : undefined
  const text = reason ?? item.description
  return text ? { reason: reason !== undefined, text } : undefined
}

function ItemText({ item, lineId }: { item: OverflowMenuItem; lineId: string }) {
  const line = lineOf(item)
  if (!line) return <>{item.label}</>
  return (
    <span className="pattern-menu__labelled">
      <span id={`${lineId}-label`}>{item.label}</span>
      <span
        id={lineId}
        className={line.reason ? 'pattern-menu__reason' : 'pattern-menu__description'}
      >
        {line.text}
      </span>
    </span>
  )
}

interface Run {
  heading?: string
  from: number
  items: OverflowMenuItem[]
}

function runsOf(items: readonly OverflowMenuItem[]): Run[] {
  const runs: Run[] = []
  items.forEach((item, index) => {
    const last = runs[runs.length - 1]
    if (!last || item.heading !== undefined)
      runs.push({ heading: item.heading, from: index, items: [item] })
    else last.items.push(item)
  })
  return runs
}

function Entries({
  items,
  onKeepFocus,
  onDone,
}: {
  items: readonly OverflowMenuItem[]
  onKeepFocus: () => void
  onDone: () => void
}) {
  const id = useId()
  return runsOf(items).map((run, r) => {
    const rows = run.items.map((item, k) => {
      const index = run.from + k
      return (
        <Fragment key={index}>
          {item.separator && index > 0 && (k > 0 || run.heading === undefined) && (
            <DropdownMenu.Separator />
          )}
          <Item item={item} onKeepFocus={onKeepFocus} onDone={onDone} />
        </Fragment>
      )
    })
    if (run.heading === undefined) return <Fragment key={`run-${r}`}>{rows}</Fragment>
    const labelId = `${id}-${r}`
    return (
      <Fragment key={`run-${r}`}>
        {run.items[0]?.separator && run.from > 0 && <DropdownMenu.Separator />}
        <DropdownMenu.Group aria-labelledby={labelId}>
          <DropdownMenu.Label id={labelId}>{run.heading}</DropdownMenu.Label>
          {rows}
        </DropdownMenu.Group>
      </Fragment>
    )
  })
}

function Item({
  item,
  onKeepFocus,
  onDone,
}: {
  item: OverflowMenuItem
  onKeepFocus: () => void
  onDone: () => void
}) {
  const className = item.danger ? 'pattern-menu__item--danger' : undefined
  const lineId = useId()
  const hasLine = lineOf(item) !== undefined
  const describedBy = hasLine ? lineId : undefined
  const labelledBy = hasLine ? `${lineId}-label` : undefined
  if (item.items && item.items.length > 0) {
    return (
      <DropdownMenu.Sub>
        <DropdownMenu.SubTrigger
          disabled={item.disabled}
          icon={item.icon}
          aria-labelledby={labelledBy}
          aria-describedby={describedBy}
        >
          <ItemText item={item} lineId={lineId} />
        </DropdownMenu.SubTrigger>
        <DropdownMenu.SubContent className={described(item.items, 'pattern-menu__sub')}>
          <Entries items={item.items} onKeepFocus={onKeepFocus} onDone={onDone} />
        </DropdownMenu.SubContent>
      </DropdownMenu.Sub>
    )
  }
  if (item.href && !item.disabled) {
    return (
      <DropdownMenu.Item asChild className={className}>
        {item.external ? (
          <a href={item.href} target="_blank" rel="noopener noreferrer">
            {item.label}
          </a>
        ) : (
          <a href={item.href}>{item.label}</a>
        )}
      </DropdownMenu.Item>
    )
  }
  return (
    <DropdownMenu.Item
      className={className}
      disabled={item.disabled}
      aria-labelledby={labelledBy}
      aria-describedby={describedBy}
      icon={item.icon}
      onSelect={() => {
        if (item.keepFocus) onKeepFocus()
        item.onSelect?.()
        onDone()
      }}
      asModalTrigger
    >
      <ItemText item={item} lineId={lineId} />
    </DropdownMenu.Item>
  )
}

export function OverflowMenu({
  label,
  tooltip,
  items,
  variant = 'secondary',
  trigger,
  align = 'end',
  open: openProp,
  onOpenChange,
}: OverflowMenuProps) {
  const keepFocus = useRef(false)
  const [ownOpen, setOwnOpen] = useState(false)
  const open = openProp ?? ownOpen
  const setOpen = (next: boolean) => {
    setOwnOpen(next)
    onOpenChange?.(next)
  }
  if (items.length === 0) return null
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        {trigger ?? (
          <IconButton variant={variant} size="icon" label={label} tooltip={tooltip}>
            <EllipsisIcon aria-hidden size={16} />
          </IconButton>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        align={align}
        className={described(safe)}
        data-row-activate-ignore
        onCloseAutoFocus={(event) => {
          if (keepFocus.current || openDialogShown()) event.preventDefault()
          keepFocus.current = false
        }}
      >
        <Entries
          items={safe}
          onKeepFocus={() => {
            keepFocus.current = true
          }}
          onDone={() => setOpen(false)}
        />
        {safe.length > 0 && danger.length > 0 && <DropdownMenu.Separator />}
        {danger.map((item, i) => (
          <Item
            key={`danger-${i}`}
            item={item}
            onKeepFocus={() => {
              keepFocus.current = true
            }}
            onDone={() => setOpen(false)}
          />
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function openDialogShown(): boolean {
  return [...document.querySelectorAll('[role="dialog"], [role="alertdialog"]')].some(
    (dialog) => dialog.getClientRects().length > 0,
  )
}
