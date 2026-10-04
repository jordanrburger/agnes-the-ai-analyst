import { Button } from '@keboola/design'
import { useEffect, useId, useRef } from 'react'
import type { AccessView, FinanceAccess } from '../api/access'
import { controlChanges } from '../ui'
import { AtStake } from './AtStake'
import { accessControlState } from './model'

export interface AccessResultDialogProps {
  title: string
  before: FinanceAccess
  after: AccessView
  onClose: () => void
}

export function AccessResultDialog({ title, before, after, onClose }: AccessResultDialogProps) {
  const titleId = useId()
  const close = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    close.current?.focus()
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [onClose])
  const changes = controlChanges(
    accessControlState(before, before.group_names),
    accessControlState(after, before.group_names),
  )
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
        <div role="status" className="tw:flex tw:flex-col tw:gap-3">
          <section aria-label="What changed" className="tw:flex tw:flex-col tw:gap-1">
            <strong>What changed</strong>
            {changes.length === 0 ? (
              <span>Nothing changed</span>
            ) : (
              <dl className="tw:grid tw:grid-cols-[auto_auto_auto_auto] tw:gap-x-3 tw:gap-y-1 tw:m-0">
                {changes.map((change) => (
                  <div key={change.field} className="tw:contents">
                    <dt>{change.field}</dt>
                    <dd className="tw:m-0 tw:text-muted-foreground">{change.before}</dd>
                    <dd className="tw:m-0" aria-hidden="true">
                      →
                    </dd>
                    <dd className="tw:m-0">{change.after}</dd>
                  </div>
                ))}
              </dl>
            )}
          </section>
          <AtStake access={after} />
        </div>
        <div className="modal-actions">
          <Button ref={close} type="button" variant="primary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </div>
  )
}
