import { FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { APPROVAL_LEVEL_OPTIONS, approvalLevelOf } from '../me-profile/approvalLevelOptions'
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
  return (
    <FormGroup>
      <Label htmlFor="agent-panel-asks-before">Asks before</Label>
      <Select
        id="agent-panel-asks-before"
        items={[
          { value: USE_DEFAULT, label: 'Use my default from Settings' },
          ...APPROVAL_LEVEL_OPTIONS,
        ]}
        value={value.level ?? USE_DEFAULT}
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
      <FormGroup.Help>Applies to you only.</FormGroup.Help>
    </FormGroup>
  )
}
