import { DropdownMenu } from '@keboola/design'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'
import { Fragment, useRef } from 'react'

export interface OverflowMenuItem {
  label: string
  href?: string
  onSelect?: () => void
  danger?: boolean
  disabled?: boolean
  disabledReason?: string
  external?: boolean
  separator?: boolean
  keepFocus?: boolean
}

export interface OverflowMenuProps {
  label: string
  tooltip?: string
  items: OverflowMenuItem[]
  variant?: 'secondary' | 'invisible'
  open?: boolean
  onOpenChange?: (open: boolean) => void
}

function Item({ item, onKeepFocus }: { item: OverflowMenuItem; onKeepFocus: () => void }) {
  const className = item.danger ? 'pattern-menu__item--danger' : undefined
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
      onSelect={() => {
        if (item.keepFocus) onKeepFocus()
        item.onSelect?.()
      }}
      asModalTrigger
    >
      {item.disabled && item.disabledReason ? (
        <span className="pattern-menu__labelled">
          {item.label}
          <span className="pattern-menu__reason">{item.disabledReason}</span>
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
  open,
  onOpenChange,
}: OverflowMenuProps) {
  const keepFocus = useRef(false)
  if (items.length === 0) return null
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  return (
    <DropdownMenu open={open} onOpenChange={onOpenChange}>
      <DropdownMenu.Trigger asChild>
        <IconButton variant={variant} size="icon" label={label} tooltip={tooltip}>
          <EllipsisIcon aria-hidden size={16} />
        </IconButton>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        align="end"
        data-row-activate-ignore
        onCloseAutoFocus={(event) => {
          if (keepFocus.current) event.preventDefault()
          keepFocus.current = false
        }}
      >
        {safe.map((item, i) => (
          <Fragment key={`${i}-${item.label}`}>
            {item.separator && i > 0 && <DropdownMenu.Separator />}
            <Item
              item={item}
              onKeepFocus={() => {
                keepFocus.current = true
              }}
            />
          </Fragment>
        ))}
        {safe.length > 0 && danger.length > 0 && <DropdownMenu.Separator />}
        {danger.map((item, i) => (
          <Item
            key={`danger-${i}-${item.label}`}
            item={item}
            onKeepFocus={() => {
              keepFocus.current = true
            }}
          />
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
