import { Select } from '@keboola/design'
import { useState } from 'react'
import { PanelField } from './PanelField'
import {
  approvalLevelOf,
  approvalLevelOptionsWithin,
  withLimitNote,
  heldToLimit,
} from '../me-profile/approvalLevelOptions'
import type { AsksBefore } from './api'

const USE_DEFAULT = 'default'

export function AsksBeforeField({
  value,
  onSave,
}: {
  value: AsksBefore
  onSave: (next: AsksBefore) => Promise<unknown>
}) {
  const [saving, setSaving] = useState(false)
  const items = [
    { value: USE_DEFAULT, label: 'Use my default from Settings' },
    ...approvalLevelOptionsWithin(value.limit),
  ]
  const selected = value.level ? heldToLimit(value.level, value.limit) : USE_DEFAULT
  const title = items.find((item) => item.value === selected)?.label
  return (
    <PanelField
      label="Asks before"
      labelId="agent-panel-asks-before-label"
      hint={withLimitNote('Applies to you only.', value.limit)}
    >
      <div title={title}>
        <Select
          id="agent-panel-asks-before"
          aria-labelledby="agent-panel-asks-before-label"
          items={items}
          value={selected}
          disabled={saving}
          onValueChange={(next) => {
            const level = !next || next === USE_DEFAULT ? null : approvalLevelOf(next)
            if ((level ?? USE_DEFAULT) === selected) return
            setSaving(true)
            void onSave({ ...value, level })
              .catch(() => undefined)
              .finally(() => setSaving(false))
          }}
        />
      </div>
    </PanelField>
  )
}
