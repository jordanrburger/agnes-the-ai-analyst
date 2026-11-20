import { DropdownMenu } from '@keboola/design'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'
import { Fragment, useId, useRef, useState, type ReactNode } from 'react'

export interface OverflowMenuItem {
  label: string
  description?: string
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
  const labelId = useId()
  const descriptionId = useId()
  const described = Boolean(item.description) && !(item.disabled && item.disabledReason)
  if (item.items && item.items.length > 0) {
    return (
      <DropdownMenu.Sub>
        <DropdownMenu.SubTrigger disabled={item.disabled}>{item.label}</DropdownMenu.SubTrigger>
        <DropdownMenu.SubContent>
          {item.items.map((child, i) => (
            <Fragment key={i}>
              {child.separator && i > 0 && <DropdownMenu.Separator />}
              <Item item={child} onKeepFocus={onKeepFocus} onDone={onDone} />
            </Fragment>
          ))}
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
      title={item.disabled ? item.disabledReason : undefined}
      aria-labelledby={described ? labelId : undefined}
      aria-describedby={described ? descriptionId : undefined}
      onSelect={() => {
        if (item.keepFocus) onKeepFocus()
        item.onSelect?.()
        onDone()
      }}
      asModalTrigger
    >
      {item.disabled && item.disabledReason ? (
        <span className="pattern-menu__labelled">
          {item.label}
          <span className="pattern-menu__reason">{item.disabledReason}</span>
        </span>
      ) : described ? (
        <span className="pattern-menu__labelled">
          <span id={labelId}>{item.label}</span>
          <span id={descriptionId} className="pattern-menu__description">
            {item.description}
          </span>
        </span>
      ) : (
        item.label
      )}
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
        data-row-activate-ignore
        onCloseAutoFocus={(event) => {
          if (keepFocus.current || openDialogShown()) event.preventDefault()
          keepFocus.current = false
        }}
      >
        {safe.map((item, i) => (
          <Fragment key={i}>
            {item.separator && i > 0 && <DropdownMenu.Separator />}
            <Item
              item={item}
              onKeepFocus={() => {
                keepFocus.current = true
              }}
              onDone={() => setOpen(false)}
            />
          </Fragment>
        ))}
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
