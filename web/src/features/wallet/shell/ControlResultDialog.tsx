import { Button } from '@keboola/design'
import { useEffect, useId, useRef } from 'react'
import type { WalletState } from '../api/controls'
import { ControlResult, personLabel, utcText, type ControlState, type ExposureView } from '../ui'

export function walletControlState(state: WalletState): ControlState {
  return {
    status: state.status,
    reason: state.status_reason,
    changed_by: state.status_changed_by ? personLabel(state.status_changed_by) : null,
    changed_at: state.status_changed_at ? utcText(state.status_changed_at) : null,
    scan_halted_reason: state.scan_halted_reason,
  }
}

export interface ControlResultDialogProps {
  title: string
  before: ControlState
  after: ControlState
  exposureBefore?: ExposureView | null
  exposure: ExposureView | null | undefined
  afterIsCurrent?: boolean
  onClose: () => void
}

export function ControlResultDialog({
  title,
  before,
  after,
  exposureBefore,
  exposure,
  afterIsCurrent = true,
  onClose,
}: ControlResultDialogProps) {
  const titleId = useId()
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    close.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])
  return (
    <div
      className="modal-backdrop is-open"
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div className="modal-card tw:flex tw:flex-col tw:gap-3">
        <h3 id={titleId}>{title}</h3>
        <ControlResult
          before={before}
          after={after}
          exposureBefore={exposureBefore}
          exposure={exposure}
        />
        {!afterIsCurrent && (
          <p role="alert">
            The record changed again right after this action. Reload the page to see its latest
            state.
          </p>
        )}
        <div className="modal-actions">
          <Button ref={close} type="button" variant="primary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  )
}
