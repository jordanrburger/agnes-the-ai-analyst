import { Presentation, X } from '@keboola/design/icons'
import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent as ReactKeyboardEvent,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  type RefObject,
} from 'react'
import { ApiError } from '../api/errors'
import { IconButton } from './IconButton'
import type { QueryLike } from './IndexPage'
import type { OverflowMenuItem } from './OverflowMenu'
import { PageHeader } from './PageHeader'
import { PageSkeleton } from './PageSkeleton'
import { RecordBar } from './RecordBar'
import { SidePanel } from './SidePanel'
import { useNarrow } from './useNarrow'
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
  /** Shown as a native Agnes page (eyebrow, title, subtitle, actions) instead of the record bar:
   *  for a page that sits in the sidebar like any other, such as an app's page in the app menu. */
  page?: { eyebrow?: string; subtitle?: string }
}

export interface ViewerPageProps<T> {
  query: QueryLike<T>
  bar: (entity: T) => ViewerBar
  banners?: (entity: T) => ReactNode
  status?: (entity: T) => ReactNode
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
  presentMode?: 'full' | 'window'
  pageScroll?: boolean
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
      if (document.fullscreenElement === node) entered = true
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

interface Width {
  key: string
  start: number
  min: number
  max: number
  grows: 1 | -1
}

const LEAD_WIDTH: Width = {
  key: 'viewer-page:lead-width',
  start: 280,
  min: 200,
  max: 480,
  grows: 1,
}
const PANEL_WIDTH: Width = {
  key: 'viewer-page:panel-width',
  start: 400,
  min: 320,
  max: 640,
  grows: -1,
}
const STEP = 16

function clamp(width: Width, px: number): number {
  return Math.round(Math.min(width.max, Math.max(width.min, px)))
}

function savedWidth(width: Width): number {
  try {
    const saved = Number(window.localStorage.getItem(width.key))
    return saved ? clamp(width, saved) : width.start
  } catch {
    return width.start
  }
}

export interface ViewerResize {
  px: number
  handle: (label: string) => ReactNode
}

const STAGE_MIN = 360

function fit(width: Width, handle: HTMLElement, next: number): number | null {
  const panel = handle.parentElement
  const shown = panel?.getBoundingClientRect().width ?? 0
  const stage = panel?.parentElement?.querySelector('.viewer-page__stage')?.getBoundingClientRect()
  const room = stage && stage.width > 0 ? shown + stage.width - STAGE_MIN : Infinity
  if (room < width.min) return null
  return clamp(width, Math.min(next, room))
}

function useWidth(width: Width): ViewerResize {
  const [px, setPx] = useState(() => savedWidth(width))
  const drag = useRef<{ x: number; px: number; last: number } | null>(null)
  useEffect(
    () => () => {
      if (drag.current) delete document.documentElement.dataset.viewerResizing
    },
    [],
  )
  const save = (value: number) => {
    setPx(value)
    try {
      window.localStorage.setItem(width.key, String(value))
    } catch {
      return
    }
  }
  const commit = (handle: HTMLElement, next: number) => {
    const value = fit(width, handle, next)
    if (value !== null) save(value)
  }
  const shownWidth = (handle: HTMLElement) =>
    Math.round(handle.parentElement?.getBoundingClientRect().width || px)
  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.currentTarget.setPointerCapture?.(event.pointerId)
    const from = shownWidth(event.currentTarget)
    drag.current = { x: event.clientX, px: from, last: from }
    document.documentElement.dataset.viewerResizing = ''
  }
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    const next = fit(
      width,
      event.currentTarget,
      drag.current.px + (event.clientX - drag.current.x) * width.grows,
    )
    if (next === null) return
    drag.current.last = next
    setPx(next)
  }
  const end = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (!drag.current) return
    const start = drag.current
    drag.current = null
    delete document.documentElement.dataset.viewerResizing
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
    commit(event.currentTarget, start.last)
  }
  const onKeyDown = (event: ReactKeyboardEvent<HTMLDivElement>) => {
    const from = shownWidth(event.currentTarget)
    const moves: Record<string, number> = {
      ArrowLeft: from - STEP * width.grows,
      ArrowRight: from + STEP * width.grows,
      Home: width.min,
      End: width.max,
    }
    if (!(event.key in moves)) return
    event.preventDefault()
    commit(event.currentTarget, moves[event.key]!)
  }
  return {
    px,
    handle: (label) => (
      <div
        role="separator"
        aria-orientation="vertical"
        aria-label={label}
        aria-valuemin={width.min}
        aria-valuemax={width.max}
        aria-valuenow={px}
        tabIndex={0}
        className="viewer-page__resize"
        data-edge={width.grows === 1 ? 'end' : 'start'}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={end}
        onPointerCancel={end}
        onLostPointerCapture={end}
        onKeyDown={onKeyDown}
        onDoubleClick={(event) => save(fit(width, event.currentTarget, width.start) ?? width.start)}
      />
    ),
  }
}

function PresentHint({ onExit }: { onExit: () => void }) {
  const touch = useNarrow('(pointer: coarse)')
  return (
    <div className="viewer-page__present-hint">
      <span>{touch ? 'Exit' : 'Esc to leave'}</span>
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
  status,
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
  pageScroll = false,
  loading,
  failed,
  notFound,
  children,
}: ViewerPageProps<T>) {
  const pageRef = useRef<HTMLDivElement | null>(null)
  const focusPanel = useRef(false)
  const focusToggle = useRef(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const leadResize = useWidth(LEAD_WIDTH)
  const panelResize = useWidth(PANEL_WIDTH)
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
  const floating = status?.(entity)
  const presented = present ? presentNotes?.(entity) : null
  const reopen = tabs.find((t) => t.value === lastPanel) ?? tabs[0] ?? null
  const lead = onLeadingChange ? (leading?.(entity) ?? null) : null
  return (
    <div
      className="viewer-page"
      ref={pageRef}
      data-page-scroll={pageScroll && !present ? '' : undefined}
    >
      {head.page ? (
        <div className="viewer-page__native">
          <PageHeader
            eyebrow={head.page.eyebrow}
            title={head.title}
            subtitle={head.page.subtitle}
            badges={head.marks}
            secondaryAction={head.secondaryAction}
            primaryAction={head.primaryAction}
            menu={head.menu}
            menuLabel={head.menuLabel}
          />
        </div>
      ) : (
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
      )}
      <div className="viewer-page__body">
        {lead && leadingOpen && onLeadingChange && (
          <ViewerLeadPanel
            label={lead.label}
            onClose={() => onLeadingChange(false)}
            resize={leadResize}
          >
            {lead.body}
          </ViewerLeadPanel>
        )}
        <div
          ref={stageRef}
          className="viewer-page__stage"
          data-presenting={present ? presentMode : undefined}
          tabIndex={present ? -1 : undefined}
          role={present ? 'dialog' : undefined}
          aria-modal={present || undefined}
          aria-label={present ? head.title : undefined}
        >
          {present
            ? presented && <div className="viewer-page__banners">{presented}</div>
            : notices && <div className="viewer-page__banners">{notices}</div>}
          <div className="viewer-page__canvas">{shown}</div>
          {floating && (
            <div className="viewer-page__status" role="status">
              {floating}
            </div>
          )}
          {present && <PresentHint onExit={leave} />}
        </div>
        {active && (
          <aside
            className="viewer-page__panel"
            aria-label={active.label}
            style={{ '--viewer-panel-width': `${panelResize.px}px` } as CSSProperties}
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
            {panelResize.handle(`Resize ${active.label}`)}
            <SidePanel
              docked
              open
              onOpenChange={(open) => {
                if (open) return
                focusToggle.current = true
                onPanelChange(null)
              }}
              title={active.label}
              tabs={
                tabs.length > 1
                  ? {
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
                    }
                  : undefined
              }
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
  resize,
  children,
}: {
  label: string
  onClose: () => void
  resize?: ViewerResize
  children: ReactNode
}) {
  return (
    <aside
      className="viewer-page__lead"
      aria-label={label}
      style={resize ? ({ '--viewer-lead-width': `${resize.px}px` } as CSSProperties) : undefined}
    >
      <SidePanel
        docked
        open
        closable={false}
        onOpenChange={(open) => !open && onClose()}
        title={label}
      >
        {children}
      </SidePanel>
      {resize?.handle(`Resize ${label}`)}
    </aside>
  )
}
