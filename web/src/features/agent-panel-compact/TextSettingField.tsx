import { FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useState } from 'react'

export function TextSettingField({
  id,
  label,
  value,
  placeholder,
  lines,
  required,
  onSave,
}: {
  id: string
  label: string
  value: string
  placeholder: string
  lines?: { min: number; max: number }
  required?: string
  onSave: (value: string) => Promise<unknown>
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const missing = required !== undefined && draft !== null && draft.trim() === ''
  const commit = () => {
    const next = draft?.trim()
    if (missing) return
    if (next === undefined || next === value.trim()) {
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
          state={missing ? 'error' : undefined}
          onValueChange={setDraft}
          onValueBlur={commit}
          onKeyDown={(event) => {
            if (event.key === 'Enter') commit()
            if (event.key === 'Escape') setDraft(null)
          }}
        />
      )}
      {missing ? <FormGroup.Help>{required}</FormGroup.Help> : null}
    </FormGroup>
  )
}
