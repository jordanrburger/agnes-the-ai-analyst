import { Button, Sheet, Tooltip, TooltipProvider } from '@keboola/design'
import { Maximize2, X } from '@keboola/design/icons'
import { useContext, useEffect, useId, useRef, type ReactNode, type Ref, type UIEvent } from 'react'
import { createPortal } from 'react-dom'
import { AppLink } from './AppLink'
import { dialogOpener, useDiscardGuard } from './DialogShell'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { InlineSidePanelContext, usePaneHost } from './PaneHost'
import { spaPortalContainer } from './spaPortalContainer'
import { useElementWidth } from './useElementWidth'
import { useNarrow } from './useNarrow'
import { Segmented } from './Segmented'

export interface SidePanelBar {
  buttons?: ReactNode
  icons?: ReactNode
  menu?: OverflowMenuItem[]
  fullPage?: { href: string; label: string }
}

export interface SidePanelTab {
  value: string
  label: ReactNode
  flag?: string
}

export interface SidePanelTabs {
  label?: string
  value: string
  onChange: (value: string) => void
  items: SidePanelTab[]
}

function TabbedLead({
  lead,
  leadEnd,
  title,
  subtitle,
  flush,
  heading,
}: {
  lead: ReactNode
  leadEnd?: ReactNode
  title: string
  subtitle?: ReactNode
  flush: boolean
  heading: boolean
}) {
  return (
    <div className="side-panel__lead" data-flush={flush ? '' : undefined}>
      {lead}
      <div className="side-panel__lead-text">
        {heading ? (
          <h2 className="side-panel__lead-title" title={title}>
            {title}
          </h2>
        ) : (
          <div className="side-panel__lead-title" title={title} aria-hidden>
            {title}
          </div>
        )}
        {subtitle && <div className="side-panel__lead-sub">{subtitle}</div>}
      </div>
      {leadEnd && <div className="side-panel__lead-end">{leadEnd}</div>}
    </div>
  )
}

function TabbedBody({
  tabs,
  bar,
  close,
  header,
  body,
  children,
}: {
  tabs: SidePanelTabs
  bar?: SidePanelBar
  close: ReactNode
  header?: ReactNode
  body: (content: ReactNode) => ReactNode
  children: ReactNode
}) {
  return (
    <TooltipProvider>
      <div className="side-panel__tabbed">
        <div className="side-panel__tabrow">
          <Segmented
            type="single"
            size="small"
            aria-label={tabs.label ?? 'Panel view'}
            className="side-panel__tabs"
            value={tabs.value}
            onValueChange={(next) => {
              if (next) tabs.onChange(next)
            }}
          >
            {tabs.items.map((tab) => (
              <Segmented.Item key={tab.value} value={tab.value}>
                {tab.label}
                {tab.flag ? (
                  <span className="side-panel__flag" role="img" aria-label={tab.flag} />
                ) : null}
              </Segmented.Item>
            ))}
          </Segmented>
          <div className="side-panel__tabbed-end">
            {bar?.buttons}
            {bar?.icons}
            {bar?.menu && bar.menu.length > 0 && (
              <OverflowMenu variant="invisible" label="More actions" items={bar.menu} />
            )}
            {close}
          </div>
        </div>
        {header}
        {body(children)}
      </div>
    </TooltipProvider>
  )
}

function PanelBar({ bar, close }: { bar?: SidePanelBar; close: ReactNode }) {
  return (
    <TooltipProvider>
      <div className="side-panel__bar">
        {bar?.buttons}
        {bar?.icons}
        {bar?.menu && bar.menu.length > 0 && (
          <OverflowMenu variant="invisible" label="More actions" items={bar.menu} />
        )}
        {bar?.fullPage && (
          <>
            <span aria-hidden className="side-panel__bar-divider" />
            <Tooltip tooltip={bar.fullPage.label} triggerAsChild>
              <Button asChild variant="invisible" size="small">
                <AppLink href={bar.fullPage.href} aria-label={bar.fullPage.label}>
                  <Maximize2 aria-hidden size={16} />
                </AppLink>
              </Button>
            </Tooltip>
          </>
        )}
        {close}
      </div>
    </TooltipProvider>
  )
}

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
  size?: PanelSize
  headless?: boolean
  modeless?: boolean
  /** A dialog stacked on the panel is open: Escape belongs to it, so the panel stays. */
  lockEscape?: boolean
  dirty?: boolean
  docked?: boolean
  tabs?: SidePanelTabs
  bar?: SidePanelBar
  closeLabel?: string
  closable?: boolean
  fill?: boolean
  bodyRef?: Ref<HTMLDivElement>
  onBodyScroll?: (event: UIEvent<HTMLDivElement>) => void
}

const OPEN_DIALOG = '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]'

export function tooltipHoldsEscape(event: KeyboardEvent, panel: Element | null): boolean {
  if (event.key !== 'Escape' || event.defaultPrevented) return false
  const poppers = Array.from(document.querySelectorAll('[data-radix-popper-content-wrapper]'))
  if (!poppers.some((popper) => popper.querySelector('[role="tooltip"]'))) return false
  const otherLayer = (popper: Element) =>
    !popper.querySelector('[role="tooltip"]') &&
    !popper.querySelector(':scope > [data-state="closed"]')
  if (poppers.some(otherLayer)) return false
  return Array.from(document.querySelectorAll(OPEN_DIALOG)).every(
    (dialog) =>
      dialog.contains(panel) ||
      (panel !== null &&
        dialog.matches('[data-side-panel]') &&
        dialog.parentElement === panel.parentElement &&
        Boolean(dialog.compareDocumentPosition(panel) & Node.DOCUMENT_POSITION_FOLLOWING)),
  )
}

type PanelSize = 'narrow' | 'default' | 'wide'

const SIZE_REM: Record<PanelSize, number> = { narrow: 26, default: 37.5, wide: 46 }

const PANEL_STYLE = (size: PanelSize, phone: boolean) => ({
  width: phone ? '100vw' : `min(${SIZE_REM[size]}rem, 100vw)`,
})

const CONTAINED_WIDTH = (size: PanelSize) => `min(${SIZE_REM[size]}rem, 100%)`

const FILLS_SCREEN_QUERY = (size: PanelSize) => `(max-width: ${SIZE_REM[size]}rem)`

const remPx = () =>
  typeof document === 'undefined'
    ? 16
    : Number.parseFloat(getComputedStyle(document.documentElement).fontSize) || 16

const PANE_NARROW = 720

const SCRIM_STYLE = {
  position: 'absolute',
  inset: 0,
  zIndex: 0,
  pointerEvents: 'auto',
  background: 'color-mix(in srgb, var(--ds-text-primary) 28%, transparent)',
} as const

function SheetPanel({
  open,
  onOpenChange: requestOpenChange,
  title,
  subtitle,
  children,
  footer,
  lead,
  leadEnd,
  flush = false,
  size = 'default',
  lockEscape = false,
  tabs,
  bar,
  closeLabel = 'Close',
  fill = false,
  bodyRef,
  onBodyScroll,
  dirty,
  modeless: asked = false,
}: SidePanelProps) {
  const host = usePaneHost()
  const inline = useContext(InlineSidePanelContext)
  const modeless = asked && host !== null
  const guard = useDiscardGuard({ open: open && !inline && !modeless, dirty })
  const onOpenChange = (next: boolean) =>
    next ? requestOpenChange(true) : guard.dismiss(() => requestOpenChange(false))
  const escapeHeld = lockEscape || guard.asking
  const contained = host !== null
  const paneWidth = useElementWidth(host?.element ?? null)
  const narrowPane = contained && paneWidth > 0 && paneWidth < PANE_NARROW
  const phone = useNarrow()
  const fillsScreen = useNarrow(FILLS_SCREEN_QUERY(size)) || phone
  const fullWidth = contained
    ? narrowPane || (paneWidth > 0 && paneWidth <= SIZE_REM[size] * remPx())
    : fillsScreen
  const openerRef = useRef<HTMLElement | null>(null)
  const wasOpenRef = useRef(false)
  if (open && !wasOpenRef.current) {
    openerRef.current = dialogOpener()
  }
  wasOpenRef.current = open
  const contentRef = useRef<HTMLDivElement | null>(null)
  const tooltipEscapeRef = useRef<KeyboardEvent | null>(null)
  const latestRef = useRef({ onOpenChange, lockEscape: escapeHeld })
  latestRef.current = { onOpenChange, lockEscape: escapeHeld }
  useEffect(() => {
    if (!open || inline) return
    const onCapture = (event: KeyboardEvent) => {
      if (latestRef.current.lockEscape || !contentRef.current) return
      if (tooltipHoldsEscape(event, contentRef.current)) tooltipEscapeRef.current = event
    }
    const onBubble = (event: KeyboardEvent) => {
      if (event !== tooltipEscapeRef.current || latestRef.current.lockEscape) return
      latestRef.current.onOpenChange(false)
    }
    window.addEventListener('keydown', onCapture, true)
    document.addEventListener('keydown', onBubble)
    return () => {
      window.removeEventListener('keydown', onCapture, true)
      document.removeEventListener('keydown', onBubble)
    }
  }, [open, inline])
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
    <>
      <Sheet open={open} onOpenChange={onOpenChange} modal={!contained}>
        {contained && open && host.element && !narrowPane && !modeless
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
          ref={contentRef}
          data-side-panel
          data-full-width={fullWidth ? '' : undefined}
          side="right"
          onInputCapture={modeless ? undefined : guard.touch}
          onSubmitCapture={guard.settle}
          container={contained ? (host.element ?? undefined) : spaPortalContainer()}
          hideOverlay={contained}
          style={
            contained
              ? {
                  position: 'absolute',
                  top: 'var(--pane-top, 0px)',
                  right: 0,
                  bottom: footer ? 'auto' : 0,
                  left: 'auto',
                  zIndex: 6,
                  width: narrowPane ? '100%' : CONTAINED_WIDTH(size),
                  maxWidth: 'none',
                  height: 'auto',
                  maxHeight: footer
                    ? 'calc(100dvh - var(--pane-top, 0px) - var(--space-4, 16px))'
                    : undefined,
                  pointerEvents: 'auto',
                }
              : PANEL_STYLE(size, phone)
          }
          onInteractOutside={(event) => {
            if (contained) event.preventDefault()
          }}
          onEscapeKeyDown={(event) => {
            const focus = document.activeElement
            if (escapeHeld) event.preventDefault()
            else if (modeless && !(focus && host?.element?.contains(focus))) event.preventDefault()
            else if (event === tooltipEscapeRef.current) tooltipEscapeRef.current = null
          }}
          onOpenAutoFocus={(event) => {
            if (!tabs && !bar) return
            event.preventDefault()
            ;(event.currentTarget as HTMLElement | null)?.focus()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            openerRef.current?.focus()
          }}
        >
          {tabs ? (
            <>
              <Sheet.Title visuallyHidden>{title}</Sheet.Title>
              <TabbedBody
                tabs={tabs}
                bar={bar}
                header={
                  lead ? (
                    <TabbedLead
                      lead={lead}
                      leadEnd={leadEnd}
                      title={title}
                      subtitle={subtitle}
                      flush={flush}
                      heading={false}
                    />
                  ) : undefined
                }
                close={
                  <Sheet.Close asChild>
                    <Button variant="invisible" size="small">
                      <X aria-hidden size={16} />
                      <span className="tw:sr-only">{closeLabel}</span>
                    </Button>
                  </Sheet.Close>
                }
                body={(content) => (
                  <Sheet.Body
                    ref={bodyRef}
                    onScroll={onBodyScroll}
                    className={[
                      'side-panel__tabbed-body',
                      footer ? '' : 'side-panel__body--end',
                      fill ? 'side-panel__body--fill' : '',
                    ]
                      .filter(Boolean)
                      .join(' ')}
                  >
                    {content}
                  </Sheet.Body>
                )}
              >
                {children}
              </TabbedBody>
            </>
          ) : (
            <>
              {bar && (
                <PanelBar
                  bar={bar}
                  close={
                    <Sheet.Close asChild>
                      <Button variant="invisible" size="small">
                        <X aria-hidden size={16} />
                        <span className="tw:sr-only">{closeLabel}</span>
                      </Button>
                    </Sheet.Close>
                  }
                />
              )}
              {lead || bar ? (
                <div className="side-panel__lead" data-flush={flush ? '' : undefined}>
                  {lead}
                  <div className="side-panel__lead-text">
                    <Sheet.Title className="side-panel__lead-title" title={title}>
                      {title}
                    </Sheet.Title>
                    {subtitle && <div className="side-panel__lead-sub">{subtitle}</div>}
                  </div>
                  {leadEnd && <div className="side-panel__lead-end">{leadEnd}</div>}
                  {!bar && (
                    <Sheet.Close asChild>
                      <Button variant="invisible" size="icon-sm">
                        <X />
                        <span className="tw:sr-only">{closeLabel}</span>
                      </Button>
                    </Sheet.Close>
                  )}
                </div>
              ) : (
                <Sheet.Header title={title} description={subtitle} />
              )}
              <Sheet.Body
                ref={bodyRef}
                onScroll={onBodyScroll}
                className={[
                  'side-panel__body',
                  footer ? '' : 'side-panel__body--end',
                  fill ? 'side-panel__body--fill' : '',
                ]
                  .filter(Boolean)
                  .join(' ')}
              >
                {children}
              </Sheet.Body>
            </>
          )}
          {footer && <Sheet.Footer onClickCapture={guard.settle}>{footer}</Sheet.Footer>}
        </Sheet.Content>
      </Sheet>
      {guard.prompt}
    </>
  )
}

function DockedPanel({
  open,
  onOpenChange,
  title,
  subtitle,
  children,
  footer,
  lead,
  leadEnd,
  flush = false,
  tabs,
  bar,
  closeLabel = 'Close',
  closable = true,
  fill = false,
  bodyRef,
  onBodyScroll,
  headless = false,
}: SidePanelProps) {
  if (!open) return null
  const hasRow = Boolean(tabs || bar)
  const close = (
    <Button
      type="button"
      variant="invisible"
      size={hasRow ? 'small' : 'icon-sm'}
      aria-label={closeLabel}
      onClick={() => onOpenChange(false)}
    >
      <X aria-hidden size={16} />
    </Button>
  )
  return (
    <div className="side-panel--docked" role="region" aria-label={title}>
      {tabs ? (
        <TabbedBody
          tabs={tabs}
          bar={bar}
          close={close}
          header={
            lead ? (
              <TabbedLead
                lead={lead}
                leadEnd={leadEnd}
                title={title}
                subtitle={subtitle}
                flush={flush}
                heading
              />
            ) : undefined
          }
          body={(content) => (
            <div
              ref={bodyRef}
              className={
                fill
                  ? 'side-panel--docked__body side-panel__body--fill'
                  : 'side-panel--docked__body'
              }
              onScroll={onBodyScroll}
            >
              {content}
            </div>
          )}
        >
          {children}
        </TabbedBody>
      ) : (
        <>
          {bar && <PanelBar bar={bar} close={close} />}
          {headless ? null : (
            <div className="side-panel__lead" data-flush={flush ? '' : undefined}>
              {lead}
              <div className="side-panel__lead-text">
                <h2 className="side-panel__lead-title" title={title}>
                  {title}
                </h2>
                {subtitle && <div className="side-panel__lead-sub">{subtitle}</div>}
              </div>
              {leadEnd && <div className="side-panel__lead-end">{leadEnd}</div>}
              {!hasRow && closable && close}
            </div>
          )}
          <div
            ref={bodyRef}
            className={
              fill ? 'side-panel--docked__body side-panel__body--fill' : 'side-panel--docked__body'
            }
            onScroll={onBodyScroll}
          >
            {children}
          </div>
        </>
      )}
      {footer && <div className="side-panel--docked__footer">{footer}</div>}
    </div>
  )
}

export function SidePanel(props: SidePanelProps) {
  const phone = useNarrow()
  if (props.docked && !phone) return <DockedPanel {...props} />
  return <SheetPanel {...props} />
}

export interface SidePanelSectionProps {
  title: string
  description?: ReactNode
  end?: ReactNode
  children?: ReactNode
}

export function SidePanelSection({ title, description, end, children }: SidePanelSectionProps) {
  const id = useId()
  return (
    <section aria-labelledby={id} className="side-panel-section">
      <div className="side-panel-section__head">
        <div className="side-panel-section__text">
          <h3 id={id} className="side-panel-section__title">
            {title}
          </h3>
          {description && <p className="side-panel-section__description">{description}</p>}
        </div>
        {end}
      </div>
      {children}
    </section>
  )
}
