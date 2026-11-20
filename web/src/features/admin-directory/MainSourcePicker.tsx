import { Select } from '@keboola/design'
import { SettingRow } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { MainSourceOut } from './mainSource'

const NONE = '__none__'

export interface MainSourcePickerProps {
  eligible: MainSourceOut['eligible']
  current: string | null
  onPick: (source: string | null) => void
}

export function MainSourcePicker({ eligible, current, onPick }: MainSourcePickerProps) {
  const items = [
    { value: NONE, label: 'None' },
    ...eligible.map((candidate) => ({
      value: candidate.source,
      label: candidate.source,
      hint: pluralize(candidate.people, 'person', 'people'),
    })),
  ]
  return (
    <SettingRow
      label="Main source of people"
      description="Your HR system: it decides who is in the directory and when they leave. Okta, Google and Microsoft then only fill in."
      control={({ controlId, descriptionId }) => (
        <Select
          id={controlId}
          aria-describedby={descriptionId}
          items={items}
          value={current ?? NONE}
          onValueChange={(value) => {
            const next = value === NONE ? null : value
            if (next !== current) onPick(next)
          }}
        />
      )}
    />
  )
}
