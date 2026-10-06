import { ButtonInline } from '@keboola/design'

export type SortOrder = 'asc' | 'desc'

export interface SortHeaderProps {
  label: string
  noun: string
  active: boolean
  order: SortOrder
  nextOrder: SortOrder
  onSort: () => void
}

export function SortHeader({ label, noun, active, order, nextOrder, onSort }: SortHeaderProps) {
  const name = active
    ? `Sort by ${noun}, ${nextOrder === 'asc' ? 'ascending' : 'descending'}`
    : `Sort by ${noun}`
  return (
    <ButtonInline type="button" color="dark" aria-label={name} onClick={onSort}>
      {label}
      {active && <span aria-hidden="true">{order === 'desc' ? ' ↓' : ' ↑'}</span>}
    </ButtonInline>
  )
}
