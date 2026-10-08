import { Sheet } from '@keboola/design'
import { useRef, type ReactNode } from 'react'

export interface SidePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  subtitle?: ReactNode
  children: ReactNode
  footer?: ReactNode
  size?: 'default' | 'wide'
}

const PANEL_STYLE = {
  default: { width: 'min(37.5rem, 100vw)' },
  wide: { width: 'min(46rem, 100vw)' },
} as const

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
  size = 'default',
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
        style={PANEL_STYLE[size]}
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
