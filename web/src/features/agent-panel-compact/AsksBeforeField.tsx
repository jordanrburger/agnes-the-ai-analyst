import { Select } from '@keboola/design'
import { useState } from 'react'
import { PanelField } from './PanelField'
import { APPROVAL_LEVEL_OPTIONS, approvalLevelOf } from '../me-profile/approvalLevelOptions'
import type { AsksBefore } from './api'

const USE_DEFAULT = 'default'

const ITEMS = [
  { value: USE_DEFAULT, label: 'Use my default from Settings' },
  ...APPROVAL_LEVEL_OPTIONS,
]

export function AsksBeforeField({
  value,
  onSave,
}: {
  value: AsksBefore
  onSave: (next: AsksBefore) => Promise<unknown>
}) {
  const [saving, setSaving] = useState(false)
  const selected = value.level ?? USE_DEFAULT
  const title = ITEMS.find((item) => item.value === selected)?.label
  return (
    <PanelField
      label="Asks before"
      labelId="agent-panel-asks-before-label"
      hint="Applies to you only."
    >
      <div title={title}>
        <Select
          id="agent-panel-asks-before"
          aria-labelledby="agent-panel-asks-before-label"
          items={ITEMS}
          value={selected}
          disabled={saving}
          onValueChange={(next) => {
            const level = !next || next === USE_DEFAULT ? null : approvalLevelOf(next)
            if (level === value.level) return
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
