import { FormGroup, Label, TextInput } from '@keboola/design'
import { useState } from 'react'
import { parseTokenCap } from './model'

const shown = (cap: number | null) => (cap === null ? '' : String(cap))

export function TokenCapField({
  cap,
  disabled,
  onSave,
}: {
  cap: number | null
  disabled: boolean
  onSave: (cap: number | null) => Promise<unknown>
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const parsed = draft === null ? null : parseTokenCap(draft)
  const commit = () => {
    if (!parsed?.ok || parsed.value === cap) {
      if (parsed?.ok) setDraft(null)
      return
    }
    setSaving(true)
    void onSave(parsed.value)
      .then(
        () => setDraft(null),
        () => undefined,
      )
      .finally(() => setSaving(false))
  }
  return (
    <FormGroup>
      <Label htmlFor="agent-panel-token-cap">Monthly token cap</Label>
      <TextInput
        id="agent-panel-token-cap"
        inputMode="numeric"
        placeholder="No cap"
        value={draft ?? shown(cap)}
        state={parsed && !parsed.ok ? 'error' : undefined}
        disabled={disabled || saving}
        onValueChange={setDraft}
        onValueBlur={commit}
        onKeyDown={(event) => {
          if (event.key === 'Enter') commit()
          if (event.key === 'Escape') setDraft(null)
        }}
      />
      {parsed && !parsed.ok ? (
        <FormGroup.Help>
          Enter a whole number of tokens, or leave it empty for no cap.
        </FormGroup.Help>
      ) : null}
    </FormGroup>
  )
}
