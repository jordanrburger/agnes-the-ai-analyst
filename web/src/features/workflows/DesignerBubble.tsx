import { Button } from '@keboola/design'
import {
  ArrowLeftIcon,
  HistoryIcon,
  MinusIcon,
  PanelBottomIcon,
  PanelRightIcon,
  XIcon,
} from '@keboola/design/icons'
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
} from 'react'
import { AgnesSparkle, IconButton, SectionTitle, StateView, useNarrow } from '../../patterns'
import { AgnesIcon } from '../../patterns/icons/AgnesIcon'
import {
  WORKFLOW_FIRST_ASK_MESSAGE,
  WORKFLOW_FRAME_READY_MESSAGE,
  designerSessionsOf,
  proposeChatSrc,
  type DesignerConversation,
} from '../chat/workflowPropose'
import { useToastsAtTop } from '../../patterns/toast'
import { FramedPage } from '../notifications/FramedPage'
import {
  DOCK_BIG_STEP,
  DOCK_DEFAULT_WIDTH,
  DOCK_MIN_HEIGHT,
  DOCK_MIN_WIDTH,
  DOCK_STEP,
  type DockLayout,
  type FittedDock,
} from './designerDock'

export type DesignerView = 'closed' | 'open' | 'minimized'

export interface DesignerDock {
  left: number
  right: number
}

export interface DesignerQuestion {
  text: string
  seq: number
}

export interface DesignerAbout {
  name: string
  title: string
}

const IGNORE = () => undefined
const SURFACE =
  'tw:flex-col tw:overflow-hidden tw:border tw:border-solid tw:border-border tw:rounded-popover tw:shadow-lg tw:bg-popover tw:text-popover-foreground'
const FRAME = 'tw:fixed tw:z-50 tw:flex tw:flex-col tw:justify-end tw:pointer-events-none'
const PHONE_SIZE = 'tw:w-full tw:h-150'
const WIDE_SIZE = 'tw:w-96 tw:max-w-[calc(100vw-1rem)] tw:h-150'
const DOCK =
  'tw:fixed tw:bottom-0 tw:z-50 tw:flex tw:flex-col tw:items-end tw:pb-4 tw:pointer-events-none'
const SIDE = 'tw:shrink-0 tw:self-stretch'
const SIDE_SURFACE = 'tw:fixed tw:z-20'
const DEFAULT_HEIGHT = 'min(448px, max(45dvh, calc(100dvh - 280px)))'
const SIDE_GAP = 16
const PILL_CLEARANCE = 8

export function dockHeight(layout: DockLayout): string {
  return layout.height === null ? DEFAULT_HEIGHT : `${layout.height}px`
}

export const DOCK_CLOSED_ROOM = '4rem'

function defaultHeight(viewport: number): number {
  return Math.round(Math.min(448, Math.max(viewport * 0.45, viewport - 280)))
}

export function DesignerBubble({
  artifactId,
  view,
  ask,
  firstAsk = null,
  onFirstAskDropped,
  onOpen,
  onMinimize,
  onClose,
  onMessage,
  dock = null,
  layout,
  onLayout,
  about = null,
  onAboutCleared,
}: {
  artifactId: string
  view: DesignerView
  ask: DesignerQuestion | null
  firstAsk?: string | null
  onFirstAskDropped?: () => void
  onOpen: () => void
  onMinimize: () => void
  onClose: () => void
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
  dock?: DesignerDock | null
  layout: FittedDock
  onLayout: (patch: Partial<DockLayout>) => void
  about?: DesignerAbout | null
  onAboutCleared?: () => void
}) {
  const panelId = useId()
  const titleId = useId()
  const phone = useNarrow()
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const failed = useCallback(() => setUnavailable(true), [])
  const base = `${artifactId}:${ask?.seq ?? 0}:${attempt}`
  const [pick, setPick] = useState<{ base: string; want: DesignerConversation; seq: number }>({
    base: '',
    want: 'current',
    seq: 0,
  })
  const want = pick.base === base ? pick.want : 'current'
  const frameKey = `${base}:${pick.seq}`
  const pendingAsk = want === 'current' ? firstAsk : null
  const [hasEarlier, setHasEarlier] = useState(false)
  const [reported, setReported] = useState<{ key: string; earlier: boolean } | null>(null)
  const viewingEarlier = reported?.key === frameKey ? reported.earlier : want === 'earlier'
  const choose = useCallback(
    (next: DesignerConversation) => {
      if (next === 'new') onFirstAskDropped?.()
      setUnavailable(false)
      setPick((prev) => ({ base, want: next, seq: prev.seq + 1 }))
    },
    [base, onFirstAskDropped],
  )
  const relay = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (
        pendingAsk &&
        message.type === WORKFLOW_FRAME_READY_MESSAGE &&
        message.artifactId === artifactId &&
        source &&
        'postMessage' in source
      ) {
        ;(source as Window).postMessage(
          { type: WORKFLOW_FIRST_ASK_MESSAGE, artifactId, text: pendingAsk },
          window.location.origin,
        )
      }
      const sessions = designerSessionsOf(message, artifactId)
      if (!sessions) {
        onMessage(message, source)
        return
      }
      setHasEarlier(sessions.earlier)
      setReported({ key: frameKey, earlier: sessions.viewing === 'earlier' })
    },
    [artifactId, pendingAsk, frameKey, onMessage],
  )
  const panel = useRef<HTMLElement>(null)
  const bubble = useRef<HTMLButtonElement>(null)
  const seen = useRef(view)
  useEffect(() => {
    const was = seen.current
    seen.current = view
    if (was === view) return
    if (view === 'open') {
      const frame = panel.current?.querySelector('iframe')
      if (frame) frame.focus()
      else panel.current?.focus()
    } else if (was === 'open') bubble.current?.focus()
  }, [view])
  const onKeyDown = useCallback(
    (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return
      event.preventDefault()
      onMinimize()
    },
    [onMinimize],
  )
  const mounted = view !== 'closed'
  const open = view === 'open'
  const fullScreen = phone && open
  const anchored = !phone && dock !== null
  const side = anchored && open && layout.placement === 'right'
  const docked = anchored && !side
  const dockLeft = docked ? dock.left : null
  const dockRight = docked ? dock.right : null
  const width = layout.width ?? DOCK_DEFAULT_WIDTH
  const surfaceHeight = docked ? dockHeight(layout) : null
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const element = box.current
    if (!element) return
    if (dockLeft === null || dockRight === null) {
      element.style.removeProperty('left')
      element.style.removeProperty('right')
    } else {
      element.style.left = `${dockLeft}px`
      element.style.right = `${dockRight}px`
    }
    if (side) element.style.width = `${width}px`
    else element.style.removeProperty('width')
  }, [dockLeft, dockRight, side, width])
  useEffect(() => {
    const surface = panel.current
    if (!surface) return
    if (surfaceHeight !== null) {
      surface.style.setProperty('height', surfaceHeight)
      return
    }
    if (!side) {
      surface.style.removeProperty('height')
      return
    }
    const place = box.current
    const fit = () => {
      const rect = place?.getBoundingClientRect()
      if (!rect) return
      const top = `max(calc(var(--app-header-height, 0px) + ${SIDE_GAP}px), ${Math.round(rect.top)}px)`
      surface.style.setProperty('top', top)
      surface.style.setProperty('left', `${Math.round(rect.left)}px`)
      surface.style.setProperty('width', `${Math.round(rect.width)}px`)
      surface.style.setProperty('height', `calc(100dvh - ${top} - ${SIDE_GAP}px)`)
    }
    fit()
    const watch = new ResizeObserver(fit)
    if (place?.parentElement) watch.observe(place.parentElement)
    window.addEventListener('scroll', fit, { passive: true })
    window.addEventListener('resize', fit)
    return () => {
      watch.disconnect()
      window.removeEventListener('scroll', fit)
      window.removeEventListener('resize', fit)
      for (const key of ['top', 'left', 'width', 'height']) surface.style.removeProperty(key)
    }
  }, [surfaceHeight, side, mounted, width])
  const pillBox = useRef<HTMLDivElement>(null)
  const pillDocked = docked && !open
  useEffect(() => {
    const pill = pillBox.current
    const holder = pill?.parentElement
    if (!pill || !holder || !pillDocked) return
    let shift = 0
    const place = () => {
      const base = holder.getBoundingClientRect()
      const left = base.left + pill.offsetLeft
      const top = base.top + pill.offsetTop
      const right = left + pill.offsetWidth
      const bottom = top + pill.offsetHeight
      let next = 0
      for (const control of document.querySelectorAll('.react-flow__controls')) {
        const r = control.getBoundingClientRect()
        if (
          r.width === 0 ||
          r.left >= right ||
          r.right <= left ||
          r.top >= bottom ||
          r.bottom <= top
        )
          continue
        next = Math.max(next, Math.ceil(right - r.left) + PILL_CLEARANCE)
      }
      if (next === shift) return
      shift = next
      if (shift) pill.style.setProperty('transform', `translateX(-${shift}px)`)
      else pill.style.removeProperty('transform')
    }
    let frame = 0
    const schedule = () => {
      if (frame === 0)
        frame = requestAnimationFrame(() => {
          frame = 0
          place()
        })
    }
    place()
    const watch = new ResizeObserver(schedule)
    watch.observe(document.body)
    const moved = new MutationObserver(schedule)
    moved.observe(document.body, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['style'],
    })
    window.addEventListener('scroll', schedule, { passive: true })
    window.addEventListener('resize', schedule)
    return () => {
      cancelAnimationFrame(frame)
      watch.disconnect()
      moved.disconnect()
      window.removeEventListener('scroll', schedule)
      window.removeEventListener('resize', schedule)
      pill.style.removeProperty('transform')
    }
  }, [pillDocked])
  const dragging = useRef(false)
  const current = () =>
    side
      ? width
      : (layout.height ??
        Math.round(
          panel.current?.getBoundingClientRect().height || defaultHeight(window.innerHeight),
        ))
  const resize = (next: number) => {
    const limit = side ? layout.maxWidth : layout.maxHeight
    const floor = side ? DOCK_MIN_WIDTH : DOCK_MIN_HEIGHT
    const value = Math.round(Math.min(Math.max(next, floor), limit))
    onLayout(side ? { width: value } : { height: value })
  }
  const frameInput = (on: boolean) => {
    const frame = panel.current?.querySelector('iframe')
    if (!frame) return
    if (on) frame.style.removeProperty('pointer-events')
    else frame.style.setProperty('pointer-events', 'none')
  }
  const onHandleDown = (event: PointerEvent<HTMLDivElement>) => {
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    dragging.current = true
    frameInput(false)
  }
  const onHandleMove = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current || !panel.current) return
    const rect = panel.current.getBoundingClientRect()
    resize(side ? rect.right - event.clientX : rect.bottom - event.clientY)
  }
  const onHandleUp = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    frameInput(true)
    if (event.currentTarget.hasPointerCapture(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
  }
  const onHandleKey = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? DOCK_BIG_STEP : DOCK_STEP
    const grow = side ? 'ArrowLeft' : 'ArrowUp'
    const shrink = side ? 'ArrowRight' : 'ArrowDown'
    if (event.key === grow) resize(current() + step)
    else if (event.key === shrink) resize(current() - step)
    else if (event.key === 'Home') resize(0)
    else if (event.key === 'End') resize(Number.MAX_SAFE_INTEGER)
    else return
    event.preventDefault()
  }
  const valueNow =
    side || typeof window === 'undefined'
      ? width
      : (layout.height ?? defaultHeight(window.innerHeight))
  useToastsAtTop(open)
  return (
    <div
      ref={box}
      className={
        fullScreen
          ? `${FRAME} tw:inset-0`
          : side
            ? SIDE
            : docked
              ? DOCK
              : `${FRAME} tw:inset-y-0 tw:right-0 tw:items-end tw:p-6`
      }
    >
      {mounted && (
        <section
          ref={panel}
          id={panelId}
          role="dialog"
          aria-labelledby={titleId}
          tabIndex={-1}
          hidden={!open}
          className={`${SURFACE} tw:pointer-events-auto ${open ? 'tw:flex' : 'tw:hidden'} ${phone ? PHONE_SIZE : side ? SIDE_SURFACE : anchored ? 'tw:relative tw:w-full' : WIDE_SIZE}`}
          onKeyDown={onKeyDown}
        >
          {anchored && (
            <div
              role="separator"
              tabIndex={0}
              aria-label="Resize the designer"
              aria-controls={panelId}
              aria-orientation={side ? 'vertical' : 'horizontal'}
              aria-valuemin={side ? DOCK_MIN_WIDTH : DOCK_MIN_HEIGHT}
              aria-valuemax={side ? layout.maxWidth : layout.maxHeight}
              aria-valuenow={valueNow}
              className={
                side
                  ? 'tw:absolute tw:inset-y-0 tw:left-0 tw:z-10 tw:w-1.5 tw:cursor-col-resize tw:touch-none'
                  : 'tw:absolute tw:inset-x-0 tw:top-0 tw:z-10 tw:h-1.5 tw:cursor-ns-resize tw:touch-none'
              }
              onPointerDown={onHandleDown}
              onPointerMove={onHandleMove}
              onPointerUp={onHandleUp}
              onPointerCancel={onHandleUp}
              onKeyDown={onHandleKey}
            />
          )}
          <div className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:border-b tw:border-solid tw:border-border tw:py-2 tw:pr-2 tw:pl-4">
            <AgnesSparkle size={16} />
            <div className="tw:flex tw:min-w-0 tw:flex-1 tw:items-center tw:gap-2">
              <SectionTitle id={titleId} className="tw:m-0 tw:text-base tw:font-semibold">
                Designer
              </SectionTitle>
              {viewingEarlier ? (
                <span className="tw:text-sm tw:text-muted-foreground">Earlier conversation</span>
              ) : about ? (
                <span className="tw:inline-flex tw:min-w-0 tw:items-center tw:gap-1 tw:rounded-full tw:bg-muted tw:py-0.5 tw:pr-1 tw:pl-2 tw:text-xs">
                  <span className="tw:max-w-48 tw:truncate" title={`About: ${about.title}`}>
                    About: {about.title}
                  </span>
                  <IconButton
                    variant="invisible"
                    size="icon-xs"
                    label={`Ask about the whole workflow, not ${about.title}`}
                    onClick={onAboutCleared}
                  >
                    <XIcon size={12} aria-hidden />
                  </IconButton>
                </span>
              ) : null}
            </div>
            {(hasEarlier || viewingEarlier) && (
              <IconButton
                variant="invisible"
                size="icon-sm"
                label={
                  viewingEarlier ? 'Back to the current conversation' : 'Show earlier conversation'
                }
                onClick={() => choose(viewingEarlier ? 'current' : 'earlier')}
              >
                {viewingEarlier ? (
                  <ArrowLeftIcon size={16} aria-hidden />
                ) : (
                  <HistoryIcon size={16} aria-hidden />
                )}
              </IconButton>
            )}
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="New conversation (the current one becomes the earlier one)"
              onClick={() => choose('new')}
            >
              <AgnesIcon name="new-chat" size={16} />
            </IconButton>
            {anchored && (side || layout.canDockRight) && (
              <IconButton
                variant="invisible"
                size="icon-sm"
                label={side ? 'Dock the designer at the bottom' : 'Dock the designer on the right'}
                onClick={() => onLayout({ placement: side ? 'bottom' : 'right' })}
              >
                {side ? (
                  <PanelBottomIcon size={16} aria-hidden />
                ) : (
                  <PanelRightIcon size={16} aria-hidden />
                )}
              </IconButton>
            )}
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Minimize the designer"
              aria-controls={panelId}
              onClick={onMinimize}
            >
              <MinusIcon size={16} aria-hidden />
            </IconButton>
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Close the designer"
              onClick={onClose}
            >
              <XIcon size={16} aria-hidden />
            </IconButton>
          </div>
          <div className="tw:min-h-0 tw:flex-1">
            {unavailable ? (
              <StateView
                state="failed"
                message="The designer chat could not be opened here."
                action={
                  <Button
                    type="button"
                    variant="secondary"
                    size="small"
                    onClick={() => {
                      setUnavailable(false)
                      setAttempt((count) => count + 1)
                    }}
                  >
                    Try again
                  </Button>
                }
              />
            ) : (
              <FramedPage
                key={frameKey}
                src={proposeChatSrc(artifactId, want === 'earlier' ? null : ask?.text, want)}
                title="Workflow designer chat"
                onLocation={IGNORE}
                onEscape={onMinimize}
                onUnavailable={failed}
                onMessage={relay}
              />
            )}
          </div>
        </section>
      )}
      {!open && (
        <div
          ref={pillBox}
          className="tw:pointer-events-auto tw:p-1 tw:rounded-popover tw:border tw:border-solid tw:border-border tw:bg-popover tw:shadow-lg tw:transition-transform tw:duration-150 tw:motion-reduce:transition-none"
        >
          <Button
            ref={bubble}
            type="button"
            variant="invisible"
            className="agnes-ai-pill"
            aria-expanded={false}
            aria-controls={mounted ? panelId : undefined}
            onClick={onOpen}
          >
            <AgnesSparkle size={16} />
            Ask the designer
          </Button>
        </div>
      )}
    </div>
  )
}
