import { Button } from '@keboola/design'
import { OverflowMenu } from '../../../patterns/OverflowMenu'
import { Ellipsis } from '@keboola/design/icons'

export interface RowMenuItem {
  key: string
  label: string
  onSelect: () => void
  pending?: boolean
  danger?: boolean
}

export interface RowMenuProps {
  label: string
  items: RowMenuItem[]
}

export function RowMenu({ label, items }: RowMenuProps) {
  return (
    <OverflowMenu
      label={label}
      items={items.map((item) => ({
        label: item.label,
        onSelect: item.onSelect,
        danger: item.danger,
        disabled: item.pending,
        disabledReason: item.pending ? 'Saving…' : undefined,
      }))}
      trigger={
        <Button type="button" variant="invisible" size="icon-xs" aria-label={label} title={label}>
          <Ellipsis aria-hidden size={16} />
        </Button>
      }
    />
  )
}
