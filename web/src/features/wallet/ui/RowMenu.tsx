import { Button } from '@keboola/design'
import { Ellipsis } from '@keboola/design/icons'
import { OverflowMenu, type OverflowMenuItem } from '../../../patterns/OverflowMenu'

export type RowMenuItem = OverflowMenuItem & { pending?: boolean }

export interface RowMenuProps {
  label: string
  items: RowMenuItem[]
}

export function RowMenu({ label, items }: RowMenuProps) {
  return (
    <OverflowMenu
      label={label}
      items={items.map(({ pending, ...item }) =>
        pending ? { ...item, disabled: true, disabledReason: 'Saving…' } : item,
      )}
      trigger={
        <Button type="button" variant="invisible" size="icon-xs" aria-label={label} title={label}>
          <Ellipsis aria-hidden size={16} />
        </Button>
      }
    />
  )
}
