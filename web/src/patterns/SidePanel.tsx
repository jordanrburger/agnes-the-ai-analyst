import { Sheet } from '@keboola/design'
import { useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { usePaneHost } from './PaneHost'
import { spaPortalContainer } from './spaPortalContainer'
import { useElementWidth } from './useElementWidth'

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

const CONTAINED_WIDTH = {
  default: 'min(37.5rem, 100%)',
  wide: 'min(46rem, 100%)',
} as const

const PANE_NARROW = 720

const SCRIM_STYLE = {
  position: 'absolute',
  inset: 0,
  zIndex: 0,
  pointerEvents: 'auto',
  background: 'color-mix(in srgb, var(--ds-text-primary) 28%, transparent)',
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
  const paneWidth = useElementWidth(host?.element ?? null)
  const narrowPane = contained && paneWidth > 0 && paneWidth < PANE_NARROW
  const openerRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(open)
  if (open && !wasOpenRef.current) {
    openerRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null
  }
  wasOpenRef.current = open

  return (
    <Sheet open={open} onOpenChange={onOpenChange} modal={!contained}>
      {contained && open && host.element && !narrowPane
        ? createPortal(
            <div
              data-pane-scrim
              aria-hidden
              style={SCRIM_STYLE}
              onClick={() => onOpenChange(false)}
            />,
            host.element,
          )
        : null}
      <Sheet.Content
        side="right"
        container={contained ? (host.element ?? undefined) : spaPortalContainer()}
        hideOverlay={contained}
        style={
          contained
            ? {
                position: 'absolute',
                top: 0,
                right: 0,
                bottom: 0,
                left: 'auto',
                zIndex: 1,
                width: narrowPane ? '100%' : CONTAINED_WIDTH[size],
                maxWidth: 'none',
                height: '100%',
                pointerEvents: 'auto',
              }
            : PANEL_STYLE[size]
        }
        onInteractOutside={(event) => {
          if (contained) event.preventDefault()
        }}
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
