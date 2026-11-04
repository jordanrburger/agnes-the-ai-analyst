import { DropdownMenu } from '@keboola/design'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'
import { Fragment, useRef, type ReactNode } from 'react'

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
  items?: OverflowMenuItem[]
}

export interface OverflowMenuProps {
  label: string
  items: OverflowMenuItem[]
  variant?: 'secondary' | 'invisible'
  trigger?: ReactNode
  align?: 'start' | 'end'
}

function Item({ item, onKeepFocus }: { item: OverflowMenuItem; onKeepFocus: () => void }) {
  const className = item.danger ? 'pattern-menu__item--danger' : undefined
  if (item.items && item.items.length > 0) {
    return (
      <DropdownMenu.Sub>
        <DropdownMenu.SubTrigger disabled={item.disabled}>{item.label}</DropdownMenu.SubTrigger>
        <DropdownMenu.SubContent>
          {item.items.map((child, i) => (
            <Fragment key={`${i}-${child.label}`}>
              {child.separator && i > 0 && <DropdownMenu.Separator />}
              <Item item={child} onKeepFocus={onKeepFocus} />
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
  items,
  variant = 'secondary',
  trigger,
  align = 'end',
}: OverflowMenuProps) {
  const keepFocus = useRef(false)
  if (items.length === 0) return null
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        {trigger ?? (
          <IconButton variant={variant} size="icon" label={label}>
            <EllipsisIcon aria-hidden size={16} />
          </IconButton>
        )}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        align={align}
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
