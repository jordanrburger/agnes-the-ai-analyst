import { FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import type { AsksBefore } from './api'
import { ASKS_BEFORE_OPTIONS, asksBeforeLevel, USE_DEFAULT } from './model'

export function AsksBeforeField({
  value,
  onSave,
}: {
  value: AsksBefore
  onSave: (next: AsksBefore) => Promise<unknown>
}) {
  const [saving, setSaving] = useState(false)
  const fallback = ASKS_BEFORE_OPTIONS.find((o) => o.value === value.effective)?.label
  return (
    <FormGroup>
      <Label htmlFor="agent-panel-asks-before">Asks before</Label>
      <Select
        id="agent-panel-asks-before"
        items={[
          {
            value: USE_DEFAULT,
            label: value.level === null && fallback ? `My default: ${fallback}` : 'My default',
          },
          ...ASKS_BEFORE_OPTIONS,
        ]}
        value={value.level ?? USE_DEFAULT}
        disabled={saving}
        onValueChange={(next) => {
          const level = asksBeforeLevel(next)
          if (level === value.level) return
          setSaving(true)
          void onSave({ ...value, level })
            .catch(() => undefined)
            .finally(() => setSaving(false))
        }}
      />
      <FormGroup.Help>Applies to you only.</FormGroup.Help>
    </FormGroup>
  )
}
