import { Button, Select } from '@keboola/design'
import type { AdminGroup } from './types'

export const ALL_GROUPS = 'all'

export function GroupFilter({
  groups,
  value,
  onChange,
}: {
  groups: AdminGroup[]
  value: string
  onChange: (value: string) => void
}) {
  const items = [
    { value: ALL_GROUPS, label: 'All groups' },
    ...groups.map((g) => ({ value: g.id, label: g.display_name || g.name })),
  ]
  return (
    <div className="tw:w-56 tw:max-w-full tw:shrink-0">
      <Select
        aria-label={`Filter by group ${items.find((item) => item.value === value)?.label ?? ''}`}
        items={items}
        value={value}
        onValueChange={onChange}
      />
    </div>
  )
}

export function AddButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button type="button" variant="primary" onClick={onClick}>
      {label}
    </Button>
  )
}
