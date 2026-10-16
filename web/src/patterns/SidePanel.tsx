import { Button, Sheet } from '@keboola/design'
import { X } from '@keboola/design/icons'
import { useContext, useEffect, useRef, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { InlineSidePanelContext, usePaneHost } from './PaneHost'
import { spaPortalContainer } from './spaPortalContainer'
import { useElementWidth } from './useElementWidth'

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
  lead,
  leadEnd,
  flush = false,
  size = 'default',
  lockEscape = false,
}: SidePanelProps) {
  const host = usePaneHost()
  const inline = useContext(InlineSidePanelContext)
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
  const overPage = open && !inline && !contained
  useEffect(() => {
    if (!overPage) return
    const root = document.documentElement
    const count = Number(root.dataset.sidePanelOpen ?? 0) + 1
    root.dataset.sidePanelOpen = String(count)
    return () => {
      const left = Number(root.dataset.sidePanelOpen ?? 1) - 1
      if (left > 0) root.dataset.sidePanelOpen = String(left)
      else delete root.dataset.sidePanelOpen
    }
  }, [overPage])

  if (inline) {
    if (!open) return null
    return (
      <div data-inline-side-panel>
        {subtitle && <div className="tw:px-6 tw:pt-4 tw:text-sm">{subtitle}</div>}
        <div style={{ padding: '0 18px' }}>{children}</div>
        {footer && (
          <div
            style={{
              position: 'sticky',
              bottom: 0,
              background: 'var(--ds-surface)',
              borderTop: '1px solid var(--ds-border)',
              padding: '12px 24px',
            }}
          >
            {footer}
          </div>
        )}
      </div>
    )
  }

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
        data-side-panel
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
        <Sheet.Body className={footer ? undefined : 'side-panel__body--end'}>{children}</Sheet.Body>
        {footer && <Sheet.Footer>{footer}</Sheet.Footer>}
      </Sheet.Content>
    </Sheet>
  )
}
