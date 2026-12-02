import { FormGroup, Label, MultiCombobox } from '@keboola/design'
import { autopilotOn } from './autopilot'
import type { Domain } from './types'

export function DomainPicker({
  id,
  domains,
  selected,
  onChange,
  disabled,
}: {
  id: string
  domains: Domain[]
  selected: readonly string[]
  onChange: (ids: string[]) => void
  disabled?: boolean
}) {
  if (autopilotOn()) return null
  const value = domains.filter((domain) => selected.includes(domain.id))
  return (
    <FormGroup>
      <Label htmlFor={id}>Domains</Label>
      <MultiCombobox<Domain>
        id={id}
        placeholder="Add a domain"
        items={domains}
        value={value}
        disabled={disabled}
        itemToStringLabel={(domain) => domain.name}
        isItemEqualToValue={(a, b) => a.id === b.id}
        onValueChange={(next) => onChange(next.map((domain) => domain.id))}
      />
    </FormGroup>
  )
}
