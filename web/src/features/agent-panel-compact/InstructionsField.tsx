import { FormGroup, Label, Textarea } from '@keboola/design'
import { useState } from 'react'

export function InstructionsField({
  instructions,
  onSave,
}: {
  instructions: string
  onSave: (instructions: string) => Promise<unknown>
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const commit = () => {
    const next = draft?.trim()
    if (next === undefined || next === instructions.trim()) {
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
      <Label htmlFor="agent-panel-instructions">Instructions</Label>
      <Textarea
        id="agent-panel-instructions"
        value={draft ?? instructions}
        placeholder="What this agent does and how"
        minRows={4}
        maxRows={14}
        disabled={saving}
        onValueChange={setDraft}
        onValueBlur={commit}
      />
    </FormGroup>
  )
}
