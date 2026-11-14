import { Presentation, X } from '@keboola/design/icons'
import { useEffect, useRef, type ReactNode, type RefObject } from 'react'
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
  presentNotes?: (entity: T) => ReactNode
  onPresentKey?: (key: string) => void
  presentMode?: 'full' | 'inline'
  loading: ReactNode
  failed?: ReactNode
  notFound: ReactNode
  children?: ReactNode
}

function isNotFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

function usePresenting(
  stage: RefObject<HTMLDivElement | null>,
  presenting: boolean,
  full: boolean,
  onExit: () => void,
  onKey?: (key: string) => void,
) {
  const exit = useRef(onExit)
  exit.current = onExit
  const key = useRef(onKey)
  key.current = onKey
  useEffect(() => {
    if (!presenting) return
    const node = stage.current
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const frame = node?.querySelector<HTMLIFrameElement>('.viewer-page__canvas iframe')
    if (frame) frame.focus()
    else node?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (!full && (event.defaultPrevented || !inStage(node, event.target))) return
      if (event.key === 'Escape') {
        exit.current()
        return
      }
      if (key.current && PRESENT_KEYS.includes(event.key)) {
        event.preventDefault()
        key.current(event.key)
      }
    }
    let entered = false
    const onFullscreen = () => {
      if (document.fullscreenElement) entered = true
      else if (entered) exit.current()
    }
    document.addEventListener('keydown', onKeyDown)
    document.addEventListener('fullscreenchange', onFullscreen)
    if (full) void node?.requestFullscreen?.().catch(() => undefined)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      document.removeEventListener('fullscreenchange', onFullscreen)
      if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined)
      if (trigger?.isConnected) trigger.focus()
    }
  }, [presenting, full, stage])
}

function inStage(stage: HTMLElement | null, target: EventTarget | null): boolean {
  if (!stage || !(target instanceof Element)) return false
  if (!stage.contains(target)) return false
  if (target instanceof HTMLElement && target.isContentEditable) return false
  return !target.closest('input, textarea, select, [contenteditable], [role="textbox"]')
}

const PRESENT_KEYS: readonly string[] = [
  'ArrowRight',
  'ArrowLeft',
  ' ',
  'PageDown',
  'PageUp',
  'Home',
  'End',
]

function PresentHint({ onExit }: { onExit: () => void }) {
  return (
    <div className="viewer-page__present-hint">
      <span>Esc to leave</span>
      <IconButton label="Leave presentation" variant="invisible" size="icon" onClick={onExit}>
        <X aria-hidden size={16} />
      </IconButton>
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
  presentNotes,
  onPresentKey,
  presentMode = 'full',
  loading,
  failed,
  notFound,
  children,
}: ViewerPageProps<T>) {
  const pageRef = useRef<HTMLDivElement | null>(null)
  const focusPanel = useRef(false)
  const focusToggle = useRef(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const present = presenting && !!onPresentingChange
  const leave = () => onPresentingChange?.(false)
  const full = present && presentMode === 'full'
  usePresenting(stageRef, present, full, leave, onPresentKey)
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
  const presented = present ? presentNotes?.(entity) : null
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
        <div
          ref={stageRef}
          className="viewer-page__stage"
          data-presenting={present ? presentMode : undefined}
          tabIndex={present ? -1 : undefined}
          role={full ? 'dialog' : undefined}
          aria-modal={full || undefined}
          aria-label={full ? head.title : undefined}
        >
          {present
            ? presented && <div className="viewer-page__banners">{presented}</div>
            : notices && <div className="viewer-page__banners">{notices}</div>}
          <div className="viewer-page__canvas">{shown}</div>
          {present && <PresentHint onExit={leave} />}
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
