import { Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, formatNumber, pluralWord, pluralize } from '../../patterns'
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

export function PublicLinkOff({
  api,
  row,
  onClose,
}: {
  api: ApiClient
  row: OutsideArtifact | null
  onClose: () => void
}) {
  const client = useQueryClient()
  const fieldId = useId()
  const [reason, setReason] = useState('')
  const turnOff = useMutation({
    mutationFn: (target: OutsideArtifact) =>
      adminArtifactsApi(api).publicLinkOff(target.artifact_id, reason.trim()),
    meta: { success: 'Public link turned off. The owner was told why.', errorShownInline: true },
    onSuccess: () => {
      setReason('')
      onClose()
      void client.invalidateQueries({ queryKey: ['admin-artifacts'] })
    },
  })
  const close = () => {
    turnOff.reset()
    onClose()
  }
  const owner = row ? row.owner_name || row.owner_email || row.owner_user_id : ''
  return (
    <ConfirmAction
      open={row !== null}
      title="Turn off this public link?"
      body={
        row
          ? `${row.title}, owned by ${owner}, was read ${pluralize(row.read_events_in_window, 'time')} in this window. The link and its link words stop working for everyone who has them. Sharing with groups, people and guests stays as it is, and the owner can turn a new public link on. Whoever already saw the data has seen it.`
          : undefined
      }
      confirmLabel="Turn off public link"
      busyLabel="Turning off…"
      busy={turnOff.isPending}
      confirmDisabled={!reason.trim()}
      confirmDisabledReason="Say why; the owner sees it."
      initialFocusId={fieldId}
      error={turnOff.isError ? humanError(turnOff.error) : undefined}
      onCancel={close}
      onConfirm={() => row && turnOff.mutate(row)}
    >
      <ReasonField
        id={fieldId}
        label="Reason (the owner sees it)"
        value={reason}
        onChange={setReason}
        disabled={turnOff.isPending}
      />
    </ConfirmAction>
  )
}

export function RetryPreviews({
  api,
  failed,
  cap,
}: {
  api: ApiClient
  failed: number
  cap: number
}) {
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
  const shown = Math.min(failed, cap)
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
        body={`${pluralize(shown, 'failed preview')} ${pluralWord(shown, 'goes', 'go')} back in the queue${failed > cap ? ` (of ${formatNumber(failed)}; run it again for the rest)` : ''}. Nothing is deleted and every preview check runs again.`}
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
