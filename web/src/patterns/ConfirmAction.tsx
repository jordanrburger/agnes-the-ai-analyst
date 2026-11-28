import { Button } from '@keboola/design'
import { useEffect, useRef, type ReactNode } from 'react'
import { DialogShell } from './DialogShell'
import { StateView } from './StateView'

export interface ConfirmActionProps {
  open: boolean
  title: string
  body?: ReactNode
  children?: ReactNode
  confirmLabel: string
  cancelLabel?: string
  busyLabel?: string
  busy: boolean
  confirmDisabled?: boolean
  confirmDisabledReason?: string
  tone?: 'danger' | 'primary'
  onCancel: () => void
  onConfirm: () => void
  /** Id of the field to focus when the dialog opens (default: Cancel). */
  initialFocusId?: string
  error?: string
  loading?: string
}

export function ConfirmAction({
  open,
  title,
  body,
  children,
  confirmLabel,
  cancelLabel = 'Cancel',
  busyLabel,
  busy,
  confirmDisabled = false,
  confirmDisabledReason,
  tone = 'danger',
  onCancel,
  onConfirm,
  initialFocusId,
  error,
  loading,
}: ConfirmActionProps) {
  const cancel = useRef<HTMLButtonElement>(null)
  const wasLoading = useRef(Boolean(loading))
  useEffect(() => {
    if (wasLoading.current && !loading && open && !initialFocusId) cancel.current?.focus()
    wasLoading.current = Boolean(loading)
  }, [loading, open, initialFocusId])
  return (
    <DialogShell
      open={open}
      title={title}
      body={body}
      onDismiss={onCancel}
      initialFocusId={initialFocusId}
      error={error}
      actions={
        loading ? null : (
          <>
            <Button ref={cancel} type="button" variant="invisible" onClick={onCancel}>
              {cancelLabel}
            </Button>
            <Button
              type="button"
              variant={tone === 'danger' ? 'danger' : 'primary'}
              disabled={busy || confirmDisabled}
              disabledReason={!busy && confirmDisabled ? confirmDisabledReason : undefined}
              onClick={onConfirm}
            >
              {busy && busyLabel ? busyLabel : confirmLabel}
            </Button>
          </>
        )
      }
    >
      {loading ? <StateView state="loading" message={loading} /> : children}
    </DialogShell>
  )
}
