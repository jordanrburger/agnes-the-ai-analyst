import { FormGroup, Label, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { AdminUser } from '../admin-users/types'

export function RenameDialog({
  user,
  open,
  busy,
  onCancel,
  onSubmit,
}: {
  user: AdminUser
  open: boolean
  busy: boolean
  onCancel: () => void
  onSubmit: (name: string) => void
}) {
  const [name, setName] = useState(user.name ?? '')
  useEffect(() => {
    if (open) setName(user.name ?? '')
  }, [open, user.name])
  const trimmed = name.trim()
  return (
    <ConfirmAction
      open={open}
      title="Rename person"
      body={`For ${user.email}`}
      tone="primary"
      confirmLabel="Save"
      busyLabel="Saving…"
      busy={busy}
      confirmDisabled={!trimmed || trimmed === (user.name ?? '')}
      onCancel={onCancel}
      onConfirm={() => onSubmit(trimmed)}
    >
      <FormGroup>
        <Label htmlFor="rename-person-input">Display name</Label>
        <TextInput id="rename-person-input" value={name} onValueChange={setName} maxLength={200} />
      </FormGroup>
    </ConfirmAction>
  )
}
