import { FormGroup, Label, Select } from '@keboola/design'
import { useId } from 'react'
import type { PageItem } from './api'
import { allowedParents } from './pageTree'

export const TOP_LEVEL = 'top'

export function ParentSelect({
  pages,
  movedId,
  value,
  disabled,
  onChange,
}: {
  pages: readonly PageItem[]
  movedId: string | null
  value: string
  disabled?: boolean
  onChange: (value: string) => void
}) {
  const id = useId()
  return (
    <FormGroup>
      <Label htmlFor={id}>Under</Label>
      <Select
        id={id}
        value={value}
        disabled={disabled}
        items={[
          { value: TOP_LEVEL, label: 'Top level' },
          ...allowedParents(pages, movedId).map((row) => ({ value: row.id, label: row.title })),
        ]}
        onValueChange={(next) => next && onChange(next)}
      />
    </FormGroup>
  )
}
