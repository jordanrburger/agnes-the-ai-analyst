import { FormGroup, Label, PasswordInput, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { ConfirmAction } from '../../patterns'

export interface TextPromptDialogProps {
  open: boolean
  title: string
  body?: string
  label: string
  initial?: string
  secret?: boolean
  confirmLabel: string
  busy: boolean
  error?: string
  onCancel: () => void
  onConfirm: (value: string) => void
}

export function TextPromptDialog({
  open,
  title,
  body,
  label,
  initial = '',
  secret = false,
  confirmLabel,
  busy,
  error,
  onCancel,
  onConfirm,
}: TextPromptDialogProps) {
  const id = useId()
  const [value, setValue] = useState(initial)
  return (
    <ConfirmAction
      open={open}
      title={title}
      body={body}
      confirmLabel={confirmLabel}
      busy={busy}
      tone="primary"
      confirmDisabled={!value.trim()}
      initialFocusId={id}
      error={error}
      onCancel={onCancel}
      onConfirm={() => onConfirm(value.trim())}
    >
      <FormGroup>
        <Label htmlFor={id}>{label}</Label>
        {secret ? (
          <PasswordInput id={id} value={value} onValueChange={setValue} />
        ) : (
          <TextInput id={id} value={value} onValueChange={setValue} />
        )}
      </FormGroup>
    </ConfirmAction>
  )
}
