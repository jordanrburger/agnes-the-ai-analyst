import { Button, DropdownMenu } from '@keboola/design'
import { Ellipsis } from '@keboola/design/icons'

export interface RowMenuItem {
  key: string
  label: string
  onSelect: () => void
  disabled?: boolean
  danger?: boolean
}

export interface RowMenuProps {
  label: string
  items: RowMenuItem[]
}

export function RowMenu({ label, items }: RowMenuProps) {
  if (items.length === 0) return null
  return (
    <DropdownMenu modal={false}>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="icon-xs" aria-label={label} title={label}>
          <Ellipsis aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end">
        {items.map((item) => (
          <DropdownMenu.Item
            key={item.key}
            disabled={item.disabled}
            style={item.danger ? { color: 'var(--ds-accent-danger-ink)' } : undefined}
            onSelect={item.onSelect}
          >
            {item.label}
          </DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
