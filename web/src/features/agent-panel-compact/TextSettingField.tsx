import { FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useState } from 'react'

export function TextSettingField({
  id,
  label,
  value,
  placeholder,
  lines,
  required = false,
  onSave,
}: {
  id: string
  label: string
  value: string
  placeholder: string
  lines?: { min: number; max: number }
  required?: boolean
  onSave: (value: string) => Promise<unknown>
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const commit = () => {
    const next = draft?.trim()
    if (next === undefined || next === value.trim() || (required && next === '')) {
      setDraft(null)
      return
    }
    setSaving(true)
    void onSave(next)
      .then(
        () => setDraft(null),
        () => undefined,
      )
      .finally(() => setSaving(false))
  }
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      {lines ? (
        <Textarea
          id={id}
          value={draft ?? value}
          placeholder={placeholder}
          minRows={lines.min}
          maxRows={lines.max}
          disabled={saving}
          onValueChange={setDraft}
          onValueBlur={commit}
        />
      ) : (
        <TextInput
          id={id}
          value={draft ?? value}
          placeholder={placeholder}
          disabled={saving}
          onValueChange={setDraft}
          onValueBlur={commit}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commit()
            if (event.key === 'Escape') setDraft(null)
          }}
        />
      )}
    </FormGroup>
  )
}
