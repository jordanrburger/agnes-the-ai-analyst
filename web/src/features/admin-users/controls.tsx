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
  return (
    <Select
      aria-label="Filter by group"
      items={[
        { value: ALL_GROUPS, label: 'All groups' },
        ...groups.map((g) => ({ value: g.id, label: g.name })),
      ]}
      value={value}
      onValueChange={onChange}
    />
  )
}

export function AddButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <Button type="button" variant="primary" onClick={onClick}>
      {label}
    </Button>
  )
}
