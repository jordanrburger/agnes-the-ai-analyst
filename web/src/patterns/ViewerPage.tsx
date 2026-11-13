import { Presentation, X } from '@keboola/design/icons'
import { useEffect, useRef, type ReactNode } from 'react'
import { ApiError } from '../api/errors'
import { IconButton } from './IconButton'
import type { QueryLike } from './IndexPage'
import type { OverflowMenuItem } from './OverflowMenu'
import { PageSkeleton } from './PageSkeleton'
import { RecordBar } from './RecordBar'
import { SidePanel } from './SidePanel'
import './ViewerPage.css'

export interface ViewerPanel {
  value: string
  label: string
  count?: number
  flag?: boolean
  body: ReactNode
  footer?: ReactNode
}

export interface ViewerLeading {
  label: string
  body: ReactNode
}

export interface ViewerBar {
  back?: { href: string; label: string } | { onClick: () => void; label: string }
  crumbs?: { label: string; href: string }[]
  lead?: ReactNode
  title: string
  marks?: ReactNode
  secondaryAction?: ReactNode
  tools?: ReactNode
  present?: boolean
  panelEntry?: { tab: string; text: string; icon?: ReactNode; count?: number }
  assistant?: ReactNode
  titleMenu?: boolean
  primaryAction?: ReactNode
  menu?: OverflowMenuItem[]
  menuLabel?: string
}

export interface ViewerPageProps<T> {
  query: QueryLike<T>
  bar: (entity: T) => ViewerBar
  banners?: (entity: T) => ReactNode
  canvas: (entity: T) => ReactNode
  panels?: (entity: T) => ViewerPanel[]
  leading?: (entity: T) => ViewerLeading | null
  leadingOpen?: boolean
  onLeadingChange?: (open: boolean) => void
  panel: string | null
  onPanelChange: (panel: string | null) => void
  lastPanel?: string | null
  presenting?: boolean
  onPresentingChange?: (presenting: boolean) => void
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode
  children?: ReactNode
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

function Present({ onExit, children }: { onExit: () => void; children: ReactNode }) {
  const root = useRef<HTMLDivElement | null>(null)
  const exit = useRef(onExit)
  exit.current = onExit
  useEffect(() => {
    const node = root.current
    node?.focus()
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') exit.current()
    }
    let entered = false
    const onFullscreen = () => {
      if (document.fullscreenElement) entered = true
      else if (entered) exit.current()
    }
    document.addEventListener('keydown', onKey)
    document.addEventListener('fullscreenchange', onFullscreen)
    void node?.requestFullscreen?.().catch(() => undefined)
    return () => {
      document.removeEventListener('keydown', onKey)
      document.removeEventListener('fullscreenchange', onFullscreen)
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined)
    }
  }, [])
  return (
    <div ref={root} className="viewer-page__present" tabIndex={-1} role="dialog" aria-modal>
      {children}
      <div className="viewer-page__present-hint">
        <span>Esc to leave</span>
        <IconButton label="Leave presentation" variant="invisible" size="icon" onClick={onExit}>
          <X aria-hidden size={16} />
        </IconButton>
      </div>
    </div>
  )
}

export function ViewerPage<T>({
  query,
  bar,
  banners,
  canvas,
  panels,
  leading,
  leadingOpen = false,
  onLeadingChange,
  panel,
  onPanelChange,
  lastPanel = null,
  presenting = false,
  onPresentingChange,
  loading,
  failed,
  notFound,
  children,
}: ViewerPageProps<T>) {
  const pageRef = useRef<HTMLDivElement | null>(null)
  const focusPanel = useRef(false)
  const focusToggle = useRef(false)
  useEffect(() => {
    const page = pageRef.current
    if (!page) return
    if (panel && focusPanel.current) {
      focusPanel.current = false
      page
        .querySelector<HTMLElement>(
          '.viewer-page__panel [aria-checked="true"], .viewer-page__panel [data-state="on"], .viewer-page__panel button',
        )
        ?.focus()
    }
    if (!panel && focusToggle.current) {
      focusToggle.current = false
      page.querySelector<HTMLElement>('.record-bar__panel')?.focus()
    }
  }, [panel])
  if (query.isPending) return <PageSkeleton kind="detail" label={loading} />
  if (query.isError) {
    if (isNotFound(query.error)) return <>{notFound}</>
    return failed !== undefined ? <>{failed}</> : null
  }
  const entity = query.data as T
  const head = bar(entity)
  const tabs = panels?.(entity) ?? []
  const active = tabs.find((t) => t.value === panel) ?? null
  const shown = canvas(entity)
  const notices = banners?.(entity)
  const reopen = tabs.find((t) => t.value === lastPanel) ?? tabs[0] ?? null
  const lead = onLeadingChange ? (leading?.(entity) ?? null) : null
  return (
    <div className="viewer-page" ref={pageRef}>
      <RecordBar
        back={head.back}
        crumbs={head.crumbs}
        leading={
          lead && onLeadingChange
            ? {
                open: leadingOpen,
                label: lead.label,
                onToggle: () => onLeadingChange(!leadingOpen),
              }
            : undefined
        }
        lead={head.lead}
        title={head.title}
        marks={head.marks}
        secondaryAction={head.secondaryAction}
        tools={
          head.tools || (head.present && onPresentingChange) ? (
            <>
              {head.tools}
              {head.present && onPresentingChange && (
                <IconButton
                  label="Present"
                  variant="invisible"
                  size="icon-sm"
                  onClick={() => onPresentingChange(true)}
                >
                  <Presentation aria-hidden size={16} />
                </IconButton>
              )}
            </>
          ) : undefined
        }
        assistant={head.assistant}
        titleMenu={head.titleMenu}
        primaryAction={head.primaryAction}
        menu={head.menu}
        menuLabel={head.menuLabel}
        panel={
          tabs.length > 0
            ? {
                open: head.panelEntry ? active?.value === head.panelEntry.tab : active !== null,
                onToggle: () => {
                  const entry = head.panelEntry?.tab
                  if (entry) {
                    const closing = active?.value === entry
                    focusPanel.current = !closing
                    onPanelChange(closing ? null : entry)
                    return
                  }
                  focusPanel.current = !active
                  onPanelChange(active ? null : (reopen?.value ?? null))
                },
                label: 'Side panel',
                flag: tabs.some((t) => t.flag),
                ...(head.panelEntry
                  ? {
                      text: head.panelEntry.text,
                      iconOnly: true,
                      icon: head.panelEntry.icon,
                      count: head.panelEntry.count,
                    }
                  : {}),
              }
            : undefined
        }
      />
      <div className="viewer-page__body">
        {lead && leadingOpen && onLeadingChange && (
          <ViewerLeadPanel label={lead.label} onClose={() => onLeadingChange(false)}>
            {lead.body}
          </ViewerLeadPanel>
        )}
        <div className="viewer-page__stage">
          {notices && <div className="viewer-page__banners">{notices}</div>}
          <div className="viewer-page__canvas">{shown}</div>
        </div>
        {active && (
          <aside
            className="viewer-page__panel"
            aria-label={active.label}
            onKeyDown={(event) => {
              if (event.key !== 'Escape' || event.defaultPrevented) return
              if (
                (event.target as HTMLElement).closest(
                  '[role="dialog"], [role="menu"], [role="listbox"]',
                )
              )
                return
              event.preventDefault()
              focusToggle.current = true
              onPanelChange(null)
            }}
          >
            <SidePanel
              docked
              open
              onOpenChange={(open) => {
                if (open) return
                focusToggle.current = true
                onPanelChange(null)
              }}
              title={active.label}
              tabs={{
                label: 'Side panel',
                value: active.value,
                onChange: (value) => onPanelChange(value),
                items: tabs.map((t) => ({
                  value: t.value,
                  label: t.count ? (
                    <>
                      {t.label} <span className="viewer-page__tab-count">{t.count}</span>
                    </>
                  ) : (
                    t.label
                  ),
                })),
              }}
              footer={active.footer}
            >
              {active.body}
            </SidePanel>
          </aside>
        )}
      </div>
      {presenting && onPresentingChange && (
        <Present onExit={() => onPresentingChange(false)}>{shown}</Present>
      )}
      {children}
    </div>
  )
}

export function ViewerLeadPanel({
  label,
  onClose,
  children,
}: {
  label: string
  onClose: () => void
  children: ReactNode
}) {
  return (
    <aside className="viewer-page__lead" aria-label={label}>
      <SidePanel docked open onOpenChange={(open) => !open && onClose()} title={label}>
        {children}
      </SidePanel>
    </aside>
  )
}
