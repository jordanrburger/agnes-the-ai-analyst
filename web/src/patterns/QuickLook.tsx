import { Button, Modal } from '@keboola/design'
import { ChevronLeft, ChevronRight } from '@keboola/design/icons'
import type { KeyboardEvent, ReactNode } from 'react'
import './QuickLook.css'

export interface QuickLookProps {
  open: boolean
  title: string
  meta?: ReactNode
  actions?: ReactNode
  children: ReactNode
  position?: { index: number; total: number }
  onPrev?: () => void
  onNext?: () => void
  onClose: () => void
}

function typing(target: EventTarget | null): boolean {
  return (
    target instanceof HTMLElement &&
    (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))
  )
}

export function QuickLook({
  open,
  title,
  meta,
  actions,
  children,
  position,
  onPrev,
  onNext,
  onClose,
}: QuickLookProps) {
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (typing(event.target) || event.metaKey || event.ctrlKey || event.altKey) return
    if (event.key === 'ArrowLeft' && onPrev) {
      event.preventDefault()
      onPrev()
    } else if (event.key === 'ArrowRight' && onNext) {
      event.preventDefault()
      onNext()
    } else if (
      event.key === ' ' &&
      !(
        event.target instanceof HTMLElement &&
        event.target.closest('button, a, [role="radio"], [role="switch"]')
      )
    ) {
      event.preventDefault()
      onClose()
    }
  }
  return (
    <Modal open={open} onOpenChange={(next) => !next && onClose()}>
      <Modal.Content size="large" className="quick-look" onKeyDown={onKeyDown}>
        <Modal.Header description={meta}>{title}</Modal.Header>
        <Modal.Body className="quick-look__body">{children}</Modal.Body>
        <Modal.Footer className="quick-look__foot">
          {(onPrev || onNext) && (
            <span className="quick-look__nav">
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label="Previous"
                disabled={!onPrev}
                onClick={onPrev}
              >
                <ChevronLeft aria-hidden size={16} />
              </Button>
              {position && (
                <span className="quick-look__pos" aria-live="polite">
                  {position.index + 1} of {position.total}
                </span>
              )}
              <Button
                type="button"
                variant="invisible"
                size="small"
                aria-label="Next"
                disabled={!onNext}
                onClick={onNext}
              >
                <ChevronRight aria-hidden size={16} />
              </Button>
            </span>
          )}
          <span className="quick-look__actions">{actions}</span>
        </Modal.Footer>
      </Modal.Content>
    </Modal>
  )
}
