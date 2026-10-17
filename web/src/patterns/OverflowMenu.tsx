import { DropdownMenu } from '@keboola/design'
import { IconButton } from './IconButton'
import { EllipsisIcon } from '@keboola/design/icons'

export interface OverflowMenuItem {
  label: string
  href?: string
  onSelect?: () => void
  danger?: boolean
  disabled?: boolean
}

export interface OverflowMenuProps {
  label: string
  items: OverflowMenuItem[]
  variant?: 'secondary' | 'invisible'
}

function Item({ item }: { item: OverflowMenuItem }) {
  const className = item.danger ? 'pattern-menu__item--danger' : undefined
  if (item.href && !item.disabled) {
    return (
      <DropdownMenu.Item asChild className={className}>
        <a href={item.href}>{item.label}</a>
      </DropdownMenu.Item>
    )
  }
  return (
    <DropdownMenu.Item
      className={className}
      disabled={item.disabled}
      onSelect={item.onSelect}
      asModalTrigger
    >
      {item.label}
    </DropdownMenu.Item>
  )
}

export function OverflowMenu({ label, items, variant = 'secondary' }: OverflowMenuProps) {
  if (items.length === 0) return null
  const safe = items.filter((item) => !item.danger)
  const danger = items.filter((item) => item.danger)
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <IconButton variant={variant} size="icon" label={label}>
          <EllipsisIcon aria-hidden size={16} />
        </IconButton>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {safe.map((item, i) => (
          <Item key={`${i}-${item.label}`} item={item} />
        ))}
        {safe.length > 0 && danger.length > 0 && <DropdownMenu.Separator />}
        {danger.map((item, i) => (
          <Item key={`danger-${i}-${item.label}`} item={item} />
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
