import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { formatNumber } from '../../patterns/numberFormat'
import { AGENT_RESPONSIBILITY_MAX } from '../people/model'

export interface ResponsibilityDialogProps {
  open: boolean
  current: string | null
  saving: boolean
  error: string | undefined
  onSave: (text: string) => void
  onClose: () => void
}

export function ResponsibilityDialog({
  open,
  current,
  saving,
  error,
  onSave,
  onClose,
}: ResponsibilityDialogProps) {
  const fieldId = useId()
  const [typed, setTyped] = useState<string | null>(null)
  const value = typed ?? current ?? ''
  const text = value.trim()
  const close = () => {
    setTyped(null)
    onClose()
  }
  const over = text.length > AGENT_RESPONSIBILITY_MAX
  const reason =
    text === ''
      ? 'Say what the agent answers for.'
      : over
        ? `Keep it to ${formatNumber(AGENT_RESPONSIBILITY_MAX)} characters.`
        : text === current
          ? 'That is what it says now.'
          : undefined
  return (
    <DialogShell
      open={open}
      title={current === null ? 'Add a responsibility' : 'Edit the responsibility'}
      body="One thing this agent answers for, in a sentence. Everyone who can see the agent can read it."
      initialFocusId={fieldId}
      dirty={typed !== null && text !== (current ?? '')}
      error={error}
      onDismiss={close}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving || reason !== undefined}
            disabledReason={saving ? undefined : reason}
            onClick={() => onSave(text)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={over ? 'error' : 'default'}>
        <Label htmlFor={fieldId}>Responsibility</Label>
        <Textarea
          id={fieldId}
          value={value}
          minRows={3}
          placeholder="Answers questions about the refund policy"
          disabled={saving}
          onValueChange={setTyped}
        />
        <FormGroup.Help>
          {formatNumber(text.length)} / {formatNumber(AGENT_RESPONSIBILITY_MAX)}
        </FormGroup.Help>
        {over && (
          <FormGroup.Error role="alert">
            Keep it to {formatNumber(AGENT_RESPONSIBILITY_MAX)} characters.
          </FormGroup.Error>
        )}
      </FormGroup>
    </DialogShell>
  )
}
