import { Sheet } from '@keboola/design'
import { useRef, type ReactNode } from 'react'

export interface SidePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  subtitle?: ReactNode
  children: ReactNode
  footer?: ReactNode
}

function spaPortalContainer(): HTMLElement | undefined {
  if (typeof document === 'undefined') return undefined
  return document.querySelector<HTMLElement>('[data-agnes-spa-portal]') ?? undefined
}
export function SidePanel({
  open,
  onOpenChange,
  title,
  subtitle,
  children,
  footer,
}: SidePanelProps) {
  const openerRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(open)
  if (open && !wasOpenRef.current) {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  wasOpenRef.current = open

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <Sheet.Content
        side="right"
        container={spaPortalContainer()}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          openerRef.current?.focus()
        }}
      >
        <Sheet.Header title={title} description={subtitle} />
        <Sheet.Body>{children}</Sheet.Body>
        {footer && <Sheet.Footer>{footer}</Sheet.Footer>}
      </Sheet.Content>
    </Sheet>
  )
}
