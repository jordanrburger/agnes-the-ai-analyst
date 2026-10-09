import { Button, Sheet } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useRef, type ReactNode } from 'react'

export interface SidePanelProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  title: string
  subtitle?: ReactNode
  children: ReactNode
  footer?: ReactNode
  /** A mark that leads the title and subtitle (a kind tile, an avatar). Gives the header its
      own bottom hairline; without it the stock sheet header is used. */
  lead?: ReactNode
  /** Sits between the title block and Close (a status pill). Only with `lead`. */
  leadEnd?: ReactNode
  /** Drops the header's hairline, so a first block can sit right under it. Only with `lead`. */
  flush?: boolean
  size?: 'default' | 'wide'
  /** A dialog stacked on the panel is open: Escape belongs to it, so the panel stays. */
  lockEscape?: boolean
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
  lead,
  leadEnd,
  flush = false,
  size = 'default',
  lockEscape = false,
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
        onEscapeKeyDown={(event) => lockEscape && event.preventDefault()}
        onCloseAutoFocus={(event) => {
          event.preventDefault()
          openerRef.current?.focus()
        }}
      >
        {lead ? (
          <div className="side-panel__lead" data-flush={flush ? '' : undefined}>
            {lead}
            <div className="side-panel__lead-text">
              <Sheet.Title className="side-panel__lead-title" title={title}>
                {title}
              </Sheet.Title>
              {subtitle && <div className="side-panel__lead-sub">{subtitle}</div>}
            </div>
            {leadEnd && <div className="side-panel__lead-end">{leadEnd}</div>}
            <Sheet.Close asChild>
              <Button variant="invisible" size="icon-sm">
                <X />
                <span className="tw:sr-only">Close</span>
              </Button>
            </Sheet.Close>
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
