import { Button } from '@keboola/design'
import { useEffect, useRef, type ReactNode } from 'react'
import { DialogShell } from './DialogShell'

export interface ResultDialogProps {
  title: string
  children: ReactNode
  closeLabel?: string
  onClose: () => void
}

export function ResultDialog({
  title,
  children,
  closeLabel = 'Close',
  onClose,
}: ResultDialogProps) {
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    close.current?.focus()
  }, [])
  return (
    <DialogShell
      open
      title={title}
      onDismiss={onClose}
      actions={
        <Button ref={close} type="button" variant="primary" onClick={onClose}>
          {closeLabel}
        </Button>
      }
    >
      {children}
    </DialogShell>
  )
}
