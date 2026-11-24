import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { LEADS_UNIT_FIELD_CODES, LEADS_UNIT_MAX, placeRefusalCode } from './placeApi'

export interface LeadsUnitDialogProps {
  open: boolean
  current: string | null
  saving: boolean
  error: unknown
  message: string | undefined
  onSave: (name: string | null) => void
  onClose: () => void
}

export function LeadsUnitDialog({
  open,
  current,
  saving,
  error,
  message,
  onSave,
  onClose,
}: LeadsUnitDialogProps) {
  const fieldId = useId()
  const [typed, setTyped] = useState<string | null>(null)
  const value = typed ?? current ?? ''
  const name = value.trim()
  const close = () => {
    setTyped(null)
    onClose()
  }
  const code = placeRefusalCode(error)
  const atField = code !== undefined && LEADS_UNIT_FIELD_CODES.includes(code)
  const slash = name.includes('/')
  const fieldError = slash ? 'A unit name cannot contain a slash.' : atField ? message : undefined
  const reason =
    name === ''
      ? current
        ? 'Type a name, or remove the unit.'
        : 'Type a name first.'
      : name === current
        ? 'That is the name it has now.'
        : slash
          ? 'A unit name cannot contain a slash.'
          : undefined
  return (
    <DialogShell
      open={open}
      title={current ? 'Change the unit it leads' : 'Lead a unit'}
      body="Name a unit this agent leads. The agents under it are its members; no person is a member."
      initialFocusId={fieldId}
      dirty={typed !== null && name !== (current ?? '')}
      error={atField ? undefined : message}
      onDismiss={close}
      actions={
        <>
          {current && (
            <Button variant="danger" disabled={saving} onClick={() => onSave(null)}>
              Remove unit
            </Button>
          )}
          <Button variant="invisible" onClick={close} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving || reason !== undefined}
            disabledReason={saving ? undefined : reason}
            onClick={() => onSave(name)}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={fieldError ? 'error' : 'default'}>
        <Label htmlFor={fieldId}>Unit name</Label>
        <TextInput
          id={fieldId}
          value={value}
          maxLength={LEADS_UNIT_MAX}
          placeholder="Refunds desk"
          disabled={saving}
          onValueChange={setTyped}
        />
        {fieldError && <FormGroup.Error role="alert">{fieldError}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}
