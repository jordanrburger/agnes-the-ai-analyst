import { FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction } from '../../patterns'
import { DATA_APPROVALS_KEY, dataApprovalsApi } from './api'

const REASON_MAX = 500

export interface RevokeTarget {
  id: string
  person: string
  artifact: string
}

export function RevokeApproval({
  api,
  target,
  onClose,
  onRevoked,
}: {
  api: ApiClient
  target: RevokeTarget | null
  onClose: () => void
  onRevoked?: () => void
}) {
  const client = useQueryClient()
  const fieldId = useId()
  const [reason, setReason] = useState('')
  const revoke = useMutation({
    mutationFn: (approval: RevokeTarget) =>
      dataApprovalsApi(api).revoke(approval.id, reason.trim()),
    meta: { success: 'Data approval revoked.', errorShownInline: true },
    onSuccess: () => {
      setReason('')
      onClose()
      onRevoked?.()
      void client.invalidateQueries({ queryKey: DATA_APPROVALS_KEY })
    },
  })
  const close = () => {
    if (revoke.isPending) return
    revoke.reset()
    setReason('')
    onClose()
  }
  return (
    <ConfirmAction
      open={target !== null}
      title="Revoke this data approval?"
      body={
        target
          ? `${target.person} stops seeing the numbers of ${target.artifact} and can still open it. An admin can allow the data again.`
          : undefined
      }
      confirmLabel="Revoke approval"
      busyLabel="Revoking…"
      busy={revoke.isPending}
      error={revoke.isError ? humanError(revoke.error) : undefined}
      onCancel={close}
      onConfirm={() => target && revoke.mutate(target)}
    >
      <FormGroup>
        <Label htmlFor={fieldId}>Reason (optional, admins see it)</Label>
        <Textarea
          id={fieldId}
          value={reason}
          onValueChange={setReason}
          maxLength={REASON_MAX}
          disabled={revoke.isPending}
        />
      </FormGroup>
    </ConfirmAction>
  )
}
