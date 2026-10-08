import { Button, Sheet } from '@keboola/design'
import { ChevronLeft } from '@keboola/design/icons'
import { useRef, type ReactNode } from 'react'
import { usePaneHost } from './PaneHost'
import { spaPortalContainer } from './spaPortalContainer'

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

const CONTAINED_STYLE = {
  position: 'absolute',
  inset: 0,
  width: '100%',
  maxWidth: 'none',
  height: '100%',
  pointerEvents: 'auto',
} as const

export function SidePanel({
  open,
  onOpenChange,
  title,
  subtitle,
  children,
  footer,
  size = 'default',
}: SidePanelProps) {
  const host = usePaneHost()
  const contained = host !== null
  const openerRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(open)
  if (open && !wasOpenRef.current) {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  wasOpenRef.current = open

  return (
    <Sheet open={open} onOpenChange={onOpenChange} modal={!contained}>
      <Sheet.Content
        side="right"
        container={contained ? (host.element ?? undefined) : spaPortalContainer()}
        hideOverlay={contained}
        style={contained ? CONTAINED_STYLE : PANEL_STYLE[size]}
        onInteractOutside={(event) => {
          if (contained) event.preventDefault()
        }}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          openerRef.current?.focus()
        }}
      >
        {contained ? (
          <div style={{ display: 'flex', alignItems: 'flex-start', padding: '8px 8px 0 4px' }}>
            <Button
              type="button"
              variant="invisible"
              size="small"
              aria-label="Back to the list"
              style={{ color: 'var(--ds-text-muted)', marginTop: 10 }}
              onClick={() => onOpenChange(false)}
            >
              <ChevronLeft aria-hidden size={16} />
              Back
            </Button>
            <div style={{ flex: 1, minWidth: 0 }}>
              <Sheet.Header title={title} description={subtitle} hideCloseIcon />
            </div>
          </div>
        ) : (
          <Sheet.Header title={title} description={subtitle} />
        )}
        <Sheet.Body>{children}</Sheet.Body>
        {footer && <Sheet.Footer>{footer}</Sheet.Footer>}
      </Sheet.Content>
    </Sheet>
  )
}
