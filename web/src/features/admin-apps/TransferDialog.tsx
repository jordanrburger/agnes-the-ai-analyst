import { Button, Checkbox, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { DialogShell } from '../../patterns'
import { readableError, type AdminAppRow, type TransferResult } from './api'

export function TransferDialog({
  app,
  transfer,
  onClose,
  onDone,
}: {
  app: AdminAppRow
  transfer: (to: string, confirmOwnerDataAccess: boolean) => Promise<TransferResult>
  onClose: () => void
  onDone: (result: TransferResult) => void
}) {
  const [email, setEmail] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const needsConfirmation = app.data_identity === 'owner'
  const run = useMutation({
    meta: { success: { inPlace: true }, errorShownInline: true },
    mutationFn: () => transfer(email.trim(), confirmed),
    onSuccess: onDone,
  })
  const ready = email.trim() !== '' && (!needsConfirmation || confirmed)
  return (
    <DialogShell
      open
      title={`Transfer ${app.name}`}
      body={`The app's service token is revoked and the app must be redeployed by its new owner. It is owned by ${app.owner_email} now.`}
      initialFocusId="transfer-owner-email"
      error={run.isError ? readableError(run.error) : undefined}
      onDismiss={onClose}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onClose}>
            Cancel
          </Button>
          <Button
            type="button"
            variant={ready && !run.isPending ? 'primary' : 'secondary'}
            disabled={run.isPending}
            disabledReason={
              email.trim() === ''
                ? 'Enter the new owner’s email.'
                : ready
                  ? undefined
                  : 'Confirm the transfer first.'
            }
            onClick={() => run.mutate()}
          >
            {run.isPending ? 'Transferring…' : 'Transfer ownership'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="transfer-owner-email">New owner&apos;s email</Label>
        <TextInput
          id="transfer-owner-email"
          type="email"
          value={email}
          placeholder="name@example.com"
          onValueChange={setEmail}
        />
      </FormGroup>
      {needsConfirmation && (
        <Checkbox checked={confirmed} onCheckedChange={(on) => setConfirmed(on === true)}>
          This app reads data as its owner, so after the transfer it reads what the new owner can
          reach
        </Checkbox>
      )}
    </DialogShell>
  )
}
