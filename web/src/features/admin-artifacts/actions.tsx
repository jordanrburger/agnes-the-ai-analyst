import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, formatNumber } from '../../patterns'
import { adminArtifactsApi, type OutsideArtifact } from './api'

const REASON_MAX = 1000

function ReasonField({
  id,
  value,
  onChange,
  disabled,
  label,
}: {
  id: string
  value: string
  onChange: (value: string) => void
  disabled: boolean
  label: string
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      <Textarea
        id={id}
        value={value}
        onValueChange={onChange}
        maxLength={REASON_MAX}
        disabled={disabled}
      />
    </FormGroup>
  )
}

export function PublicLinkOff({ api, row }: { api: ApiClient; row: OutsideArtifact }) {
  const client = useQueryClient()
  const fieldId = useId()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const turnOff = useMutation({
    mutationFn: () => adminArtifactsApi(api).publicLinkOff(row.artifact_id, reason.trim()),
    meta: { success: 'Public link turned off. The owner was told why.', errorShownInline: true },
    onSuccess: () => {
      setOpen(false)
      setReason('')
      void client.invalidateQueries({ queryKey: ['admin-artifacts'] })
    },
  })
  const close = () => {
    turnOff.reset()
    setOpen(false)
  }
  const owner = row.owner_name || row.owner_email || row.owner_user_id
  return (
    <>
      <Button type="button" variant="secondary" size="small" onClick={() => setOpen(true)}>
        Turn off public link
      </Button>
      <ConfirmAction
        open={open}
        title="Turn off this public link?"
        body={`${row.title}, owned by ${owner}, was read ${formatNumber(row.read_events_in_window)} times in this window. The link stops working for everyone who has it. Sharing with groups, people and guests stays as it is, and the owner can turn a new link on. Whoever already saw the data has seen it.`}
        confirmLabel="Turn off public link"
        busyLabel="Turning off…"
        busy={turnOff.isPending}
        confirmDisabled={!reason.trim()}
        confirmDisabledReason="Say why; the owner sees it."
        initialFocusId={fieldId}
        error={turnOff.isError ? humanError(turnOff.error) : undefined}
        onCancel={close}
        onConfirm={() => turnOff.mutate()}
      >
        <ReasonField
          id={fieldId}
          label="Reason (the owner sees it)"
          value={reason}
          onChange={setReason}
          disabled={turnOff.isPending}
        />
      </ConfirmAction>
    </>
  )
}

export function RetryPreviews({ api, failed }: { api: ApiClient; failed: number }) {
  const client = useQueryClient()
  const fieldId = useId()
  const [open, setOpen] = useState(false)
  const [reason, setReason] = useState('')
  const retry = useMutation({
    mutationFn: () => adminArtifactsApi(api).retryPreviews(reason.trim()),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: () => {
      setOpen(false)
      setReason('')
      void client.invalidateQueries({ queryKey: ['admin-artifacts'] })
    },
  })
  const close = () => {
    retry.reset()
    setOpen(false)
  }
  const shown = Math.min(failed, 500)
  return (
    <>
      <Button
        type="button"
        variant="secondary"
        disabled={failed === 0}
        disabledReason={failed === 0 ? 'No current version has a failed preview.' : undefined}
        onClick={() => setOpen(true)}
      >
        Retry failed previews
      </Button>
      <ConfirmAction
        open={open}
        title="Retry failed previews?"
        body={`${formatNumber(shown)} failed previews go back in the queue${failed > 500 ? ` (of ${formatNumber(failed)}; run it again for the rest)` : ''}. Nothing is deleted and every preview check runs again.`}
        confirmLabel="Retry previews"
        busyLabel="Queuing…"
        busy={retry.isPending}
        tone="primary"
        confirmDisabled={!reason.trim()}
        confirmDisabledReason="Say why; it is kept in the audit log as a reference."
        initialFocusId={fieldId}
        error={retry.isError ? humanError(retry.error) : undefined}
        onCancel={close}
        onConfirm={() => retry.mutate()}
      >
        <ReasonField
          id={fieldId}
          label="Reason"
          value={reason}
          onChange={setReason}
          disabled={retry.isPending}
        />
      </ConfirmAction>
    </>
  )
}
