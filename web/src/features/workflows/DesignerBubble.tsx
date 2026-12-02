import { Button } from '@keboola/design'
import { RotateCcwIcon, XIcon } from '@keboola/design/icons'
import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from 'react'
import { IconButton, StateView, useNarrow } from '../../patterns'
import {
  DockHeader,
  DockLauncher,
  DockSeam,
  dockEscape,
  floatSurfaceClass,
  useFloatWindow,
} from '../../patterns/AgnesDock'
import {
  WORKFLOW_ASK_MESSAGE,
  WORKFLOW_FRAME_READY_MESSAGE,
  WORKFLOW_START_OVER_MESSAGE,
  proposeChatSrc,
  startOverStateOf,
  type StartOverState,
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
const PHONE_SIZE = 'tw:w-full tw:h-full'
const WIDE_SIZE = 'tw:w-96 tw:max-w-[calc(100vw-1rem)] tw:h-150'
const LAUNCHER = 'tw:fixed tw:bottom-0 tw:z-50 tw:flex tw:flex-col tw:pointer-events-none'
const SLOT = 'tw:shrink-0 tw:self-stretch'
const PINNED = 'tw:fixed tw:z-20 tw:flex tw:flex-col tw:bg-background tw:text-foreground'
const PINNED_SIDE = `${PINNED} tw:border-l tw:border-border`
const PINNED_BOTTOM = `${PINNED} tw:border-t tw:border-border`
const PANE = 'tw:min-h-0 tw:flex-1 tw:flex-col tw:overflow-hidden'
const RIGHT_TOO_NARROW = 'Needs a wider window, or the diagram gets too narrow'
const START_OVER_BLOCKED: Partial<Record<StartOverState, string>> = {
  empty: 'Nothing to start over yet',
  busy: 'The designer is busy. Try again once it is done',
}

export const DOCK_CLOSED_ROOM = '4rem'

export function dockHeight(layout: FittedDock): string {
  return `${layout.bottomHeight}px`
}

export function DesignerBubble({
  artifactId,
  view,
  ask,
  firstAsk = null,
  onFirstAskDropped,
  onOpen,
  onMinimize,
  onMessage,
  dock = null,
  layout,
  onLayout,
  about = null,
  onAboutCleared,
  workflowName = null,
}: {
  artifactId: string
  view: DesignerView
  ask: DesignerQuestion | null
  firstAsk?: string | null
  onFirstAskDropped?: () => void
  onOpen: (text?: string) => void
  onMinimize: () => void
  onMessage: (message: Record<string, unknown>, source: MessageEventSource | null) => void
  dock?: DesignerDock | null
  layout: FittedDock
  onLayout: (patch: Partial<DockLayout>) => void
  about?: DesignerAbout | null
  onAboutCleared?: () => void
  workflowName?: string | null
}) {
  const panelId = useId()
  const phone = useNarrow()
  const [unavailable, setUnavailable] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const failed = useCallback(() => setUnavailable(true), [])
  const mounted = view !== 'closed'
  const frameKey = `${artifactId}:${attempt}`
  const [opened, setOpened] = useState<{ key: string; src: string; seq: number } | null>(null)
  const openKey = mounted ? frameKey : null
  if (openKey !== (opened?.key ?? null)) {
    setOpened(
      openKey === null
        ? null
        : { key: openKey, src: proposeChatSrc(artifactId, ask?.text), seq: ask?.seq ?? 0 },
    )
  }
  const frameWindow = useRef<Window | null>(null)
  const outbox = useRef<{ id: string; text: string; send: boolean }[]>([])
  const flush = useCallback(() => {
    const target = frameWindow.current
    if (!target) return
    for (const item of outbox.current.splice(0)) {
      target.postMessage(
        { type: WORKFLOW_ASK_MESSAGE, artifactId, ...item },
        window.location.origin,
      )
    }
  }, [artifactId])
  const openedKey = opened?.key ?? null
  const queuedSeq = useRef(0)
  useEffect(() => {
    frameWindow.current = null
    queuedSeq.current = 0
  }, [openedKey])
  useEffect(() => {
    if (!opened || !ask || ask.seq <= Math.max(opened.seq, queuedSeq.current)) return
    queuedSeq.current = ask.seq
    outbox.current.push({ id: `ask-${ask.seq}`, text: ask.text, send: false })
    flush()
  }, [ask, opened, flush])
  const sendSeq = useRef(0)
  useEffect(() => {
    if (!opened || !firstAsk) return
    sendSeq.current += 1
    outbox.current.push({ id: `send-${sendSeq.current}`, text: firstAsk, send: true })
    onFirstAskDropped?.()
    flush()
  }, [firstAsk, opened, flush, onFirstAskDropped])
  const [reported, setReported] = useState<{ key: string; state: StartOverState } | null>(null)
  const startOver = reported?.key === frameKey ? reported.state : 'empty'
  const relay = useCallback(
    (message: Record<string, unknown>, source: MessageEventSource | null) => {
      if (
        message.type === WORKFLOW_FRAME_READY_MESSAGE &&
        message.artifactId === artifactId &&
        source &&
        'postMessage' in source
      ) {
        frameWindow.current = source as Window
        flush()
      }
      const state = startOverStateOf(message, artifactId)
      if (state === null) {
        onMessage(message, source)
        return
      }
      setReported({ key: frameKey, state })
    },
    [artifactId, flush, frameKey, onMessage],
  )
  const panel = useRef<HTMLElement>(null)
  const askStartOver = useCallback(() => {
    onFirstAskDropped?.()
    panel.current
      ?.querySelector('iframe')
      ?.contentWindow?.postMessage(
        { type: WORKFLOW_START_OVER_MESSAGE, artifactId },
        window.location.origin,
      )
  }, [artifactId, onFirstAskDropped])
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
      dockEscape(event, onMinimize, () => panel.current)
    },
    [onMinimize],
  )
  const open = view === 'open'
  const fullScreen = phone && open
  const anchored = !phone && dock !== null
  const floating = !phone && open && layout.placement === 'float'
  const float = useFloatWindow({
    box: layout.float ?? null,
    area: () => ({ width: window.innerWidth, height: window.innerHeight }),
    onBox: (next) => onLayout({ float: next }),
    enabled: floating,
  })
  const docked = anchored && open && !floating
  const side = docked && layout.placement === 'right'
  const bottom = docked && !side
  const launcherLeft = anchored && !open ? dock.left : null
  const launcherRight = anchored && !open ? dock.right : null
  const width = layout.width ?? DOCK_DEFAULT_WIDTH
  const height = bottom ? layout.bottomHeight : null
  const box = useRef<HTMLDivElement>(null)
  const pinned = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    const element = box.current
    if (!element) return
    if (launcherLeft === null || launcherRight === null) {
      element.style.removeProperty('left')
      element.style.removeProperty('right')
    } else {
      element.style.left = `${launcherLeft}px`
      element.style.right = `${launcherRight}px`
    }
    if (side) element.style.width = `${width}px`
    else element.style.removeProperty('width')
  }, [launcherLeft, launcherRight, side, width])
  useLayoutEffect(() => {
    const pane = pinned.current
    const slot = box.current
    if (!pane || !slot) return
    const keys = ['top', 'bottom', 'left', 'right', 'height']
    if (!side && !bottom) {
      for (const key of keys) pane.style.removeProperty(key)
      return
    }
    const fit = () => {
      const rect = slot.getBoundingClientRect()
      pane.style.setProperty('bottom', '0px')
      if (side) {
        pane.style.setProperty(
          'top',
          `max(var(--app-header-height, 0px), ${Math.round(rect.top)}px)`,
        )
        pane.style.setProperty('left', `${Math.round(rect.left)}px`)
        pane.style.setProperty('right', '0px')
        pane.style.removeProperty('height')
      } else if (dock) {
        pane.style.removeProperty('top')
        pane.style.setProperty('left', `${dock.left}px`)
        pane.style.setProperty('right', `${dock.right}px`)
        pane.style.setProperty('height', `${height}px`)
      }
    }
    fit()
    if (!side) return
    const watch = new ResizeObserver(fit)
    if (slot.parentElement) watch.observe(slot.parentElement)
    window.addEventListener('scroll', fit, { passive: true })
    window.addEventListener('resize', fit)
    return () => {
      watch.disconnect()
      window.removeEventListener('scroll', fit)
      window.removeEventListener('resize', fit)
    }
  }, [side, bottom, width, height, dock, mounted])
  const frameInput = (on: boolean) => {
    const frame = panel.current?.querySelector('iframe')
    if (!frame) return
    if (on) frame.style.removeProperty('pointer-events')
    else frame.style.setProperty('pointer-events', 'none')
  }
  const seam = docked ? (
    <DockSeam
      orientation={side ? 'vertical' : 'horizontal'}
      label="Resize the designer"
      value={side ? width : (height ?? DOCK_MIN_HEIGHT)}
      min={side ? DOCK_MIN_WIDTH : DOCK_MIN_HEIGHT}
      max={side ? layout.maxWidth : layout.maxHeight}
      step={DOCK_STEP}
      bigStep={DOCK_BIG_STEP}
      measure={({ clientX, clientY }) => {
        frameInput(false)
        if (side) {
          const rect = box.current?.getBoundingClientRect()
          return rect ? rect.right - clientX : width
        }
        return window.innerHeight - clientY
      }}
      onChange={(value) => onLayout(side ? { width: value } : { height: value })}
      onCommit={() => frameInput(true)}
      onReset={() => onLayout(side ? { width: null } : { height: null })}
      className={
        side
          ? 'agnes-dock-beside-seam tw:absolute tw:inset-y-0'
          : 'agnes-dock-seam--overlap'
      }
    />
  ) : null
  useToastsAtTop(open)
  const wrapper = fullScreen
    ? `${FRAME} tw:inset-0`
    : side
      ? SLOT
      : bottom
        ? ''
        : !open
          ? anchored
            ? LAUNCHER
            : `${LAUNCHER} tw:inset-x-0`
          : `${FRAME} tw:inset-y-0 tw:right-0 tw:items-end tw:p-6`
  const surface = floating
    ? `tw:fixed ${floatSurfaceClass}`
    : docked
      ? PANE
      : `${SURFACE} ${phone ? PHONE_SIZE : WIDE_SIZE}`
  return (
    <div ref={box} className={wrapper}>
      <div
        ref={pinned}
        className={side ? PINNED_SIDE : bottom ? PINNED_BOTTOM : 'tw:contents'}
        onKeyDown={
          docked ? (event) => dockEscape(event, onMinimize, () => pinned.current) : undefined
        }
      >
        {seam}
        {mounted && (
          <section
            ref={(element) => {
              panel.current = element
              float.ref(element)
            }}
            id={panelId}
            role="dialog"
            aria-label="Designer"
            tabIndex={-1}
            hidden={!open}
            className={`${surface} tw:pointer-events-auto tw:outline-none ${open ? 'tw:flex' : 'tw:hidden'}`}
            style={float.style}
            onKeyDown={onKeyDown}
          >
            {float.moveHandle}
            <div className="tw:border-b tw:border-border">
              <DockHeader
                title="Designer"
                extra={
                  about ? (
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
                  ) : null
                }
                onNew={askStartOver}
                newLabel="Start over"
                newTooltip="Start over: the designer forgets this conversation, which stays here to read"
                newIcon={<RotateCcwIcon size={16} aria-hidden />}
                newDisabledReason={START_OVER_BLOCKED[startOver]}
                placements={
                  anchored
                    ? {
                        current: layout.placement,
                        canDockRight: layout.canDockRight,
                        rightReason: RIGHT_TOO_NARROW,
                        onPlace: (placement) => {
                          onLayout({ placement })
                          window.requestAnimationFrame(() => panel.current?.focus())
                        },
                      }
                    : null
                }
                onHide={onMinimize}
                backTo={phone ? (workflowName ?? 'the workflow') : null}
                wide={bottom}
              />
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
              ) : opened ? (
                <FramedPage
                  key={opened.key}
                  src={opened.src}
                  title="Workflow designer chat"
                  onLocation={IGNORE}
                  onEscape={onMinimize}
                  onUnavailable={failed}
                  onMessage={relay}
                />
              ) : null}
            </div>
            {float.sizeHandle}
          </section>
        )}
      </div>
      {!open && (
        <DockLauncher
          ref={bubble}
          className="tw:pointer-events-auto tw:w-full"
          askLabel="Ask the designer to change this workflow…"
          onAsk={onOpen}
          resume={
            mounted ? { title: 'this conversation', waiting: null, onOpen: () => onOpen() } : null
          }
          controls={mounted ? panelId : undefined}
          shortcut={!phone}
        />
      )}
    </div>
  )
}
