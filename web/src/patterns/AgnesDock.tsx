import { Button } from '@keboola/design'
import {
  ChevronDown,
  Minus,
  PanelBottom,
  PanelBottomClose,
  PanelRight,
  PanelRightClose,
  PictureInPicture2,
  Plus,
} from 'lucide-react'
import {
  forwardRef,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { AgnesSparkle } from './AgnesSparkle'
import { chatColumn } from './ChatThread'
import { AiBeam } from './motion'
import { IconButton } from './IconButton'
import { OverflowMenu, type OverflowMenuItem } from './OverflowMenu'
import { StatusMark } from './StatusMark'
import {
  clampFloat,
  dockShortcutLabel,
  FLOAT_DEFAULT,
  FLOAT_MIN,
  isDockShortcut,
  type DockPlacement,
  type FloatBox,
} from './agnesDockLayout'
import './AgnesDock.css'

// The pieces every docked Agnes conversation shares. A host (the Ask under an
// app, the workflow designer) owns where the dock attaches; these own how it
// looks and behaves once there: one header, one way to hide it, one collapsed
// bar, the same resize handles and the same floating window.

const HIDE_ICON: Record<DockPlacement, ReactNode> = {
  bottom: <PanelBottomClose aria-hidden size={16} />,
  right: <PanelRightClose aria-hidden size={16} />,
  float: <Minus aria-hidden size={16} />,
}

export interface DockPlacements {
  current: DockPlacement
  canDockRight: boolean
  rightReason: string
  onPlace: (placement: DockPlacement) => void
}

export function placementItems(placements: DockPlacements): OverflowMenuItem[] {
  const { current, canDockRight, rightReason, onPlace } = placements
  const items: OverflowMenuItem[] = []
  if (current !== 'bottom')
    items.push({
      label: 'Move to bottom',
      icon: <PanelBottom aria-hidden size={14} />,
      onSelect: () => onPlace('bottom'),
    })
  if (current !== 'right')
    items.push({
      label: 'Move to right side',
      icon: <PanelRight aria-hidden size={14} />,
      disabled: !canDockRight,
      disabledReason: canDockRight ? undefined : rightReason,
      onSelect: () => onPlace('right'),
    })
  if (current !== 'float')
    items.push({
      label: 'Pop out as a window',
      icon: <PictureInPicture2 aria-hidden size={14} />,
      onSelect: () => onPlace('float'),
    })
  return items
}

export interface DockHeaderProps {
  title: string
  switcher?: { label: string; items: OverflowMenuItem[] } | null
  extra?: ReactNode
  onNew?: (() => void) | null
  newLabel?: string
  newTooltip?: string
  newIcon?: ReactNode
  newDisabledReason?: string
  placements: DockPlacements | null
  more?: OverflowMenuItem[]
  onHide: () => void
  backTo?: string | null
  wide?: boolean
}

export function DockHeader({
  title,
  switcher = null,
  extra = null,
  onNew = null,
  newLabel = 'New conversation',
  newTooltip,
  newIcon = null,
  newDisabledReason,
  placements,
  more = [],
  onHide,
  backTo = null,
  wide = false,
}: DockHeaderProps) {
  const moves = placements ? placementItems(placements) : []
  const menu: OverflowMenuItem[] = [
    ...moves,
    ...more.map((item, index) =>
      index === 0 && moves.length > 0 ? { ...item, separator: true } : item,
    ),
  ]
  const where = placements?.current ?? 'bottom'
  return (
    <header className="tw:flex tw:min-w-0 tw:shrink-0 tw:flex-col tw:px-3 tw:py-1.5">
      {backTo && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          className="tw:shrink-0 tw:justify-start tw:self-start"
          onClick={onHide}
        >
          <ChevronDown aria-hidden size={14} />
          {`Back to ${backTo}`}
        </Button>
      )}
      <div
        className="tw:mx-auto tw:flex tw:w-full tw:min-w-0 tw:items-center tw:gap-1"
        style={wide ? undefined : chatColumn}
      >
        <span className="tw:flex tw:min-w-0 tw:flex-1 tw:items-center tw:gap-2">
          {switcher ? (
            <OverflowMenu
              label={switcher.label}
              align="start"
              items={switcher.items}
              trigger={
                <Button
                  type="button"
                  variant="invisible"
                  size="small"
                  className="tw:min-w-0 tw:max-w-full"
                  aria-label={`${title}, switch conversation`}
                >
                  <span className="tw:min-w-0 tw:truncate" title={title}>
                    {title}
                  </span>
                  <ChevronDown aria-hidden size={14} className="tw:shrink-0" />
                </Button>
              }
            />
          ) : (
            <span
              className="tw:min-w-0 tw:truncate tw:px-2 tw:text-sm tw:font-semibold"
              title={title}
            >
              {title}
            </span>
          )}
          {extra}
        </span>
        {onNew && (
          <IconButton
            label={newLabel}
            tooltip={newTooltip}
            variant="invisible"
            size="icon-sm"
            disabledReason={newDisabledReason}
            onClick={onNew}
          >
            {newIcon ?? <Plus aria-hidden size={16} />}
          </IconButton>
        )}
        {menu.length > 0 && (
          <OverflowMenu label="Conversation options" variant="invisible" items={menu} />
        )}
        {!backTo && (
          <IconButton
            label="Hide"
            tooltip={`Hide · ${dockShortcutLabel()}`}
            variant="invisible"
            size="icon-sm"
            onClick={onHide}
          >
            {HIDE_ICON[where]}
          </IconButton>
        )}
      </div>
    </header>
  )
}

export type DockWaiting = string | null

export interface DockLauncherProps {
  askLabel: string
  onAsk: (text?: string) => void
  resume?: {
    title: string
    waiting: DockWaiting
    busy?: boolean
    onOpen: () => void
  } | null
  note?: ReactNode
  controls?: string
  shortcut?: boolean
  className?: string
}

// The dock folded away: one field that looks like the composer it opens into.
// The left part starts a question (typing a letter on it opens the dock with
// that letter already in the box); the quiet right part, when there is a
// conversation, continues it and carries the shortcut that does the same.
export const DockLauncher = forwardRef<HTMLButtonElement, DockLauncherProps>(function DockLauncher(
  { askLabel, onAsk, resume = null, note = null, controls, shortcut = true, className = '' },
  ref,
) {
  const [hovered, setHovered] = useState(false)
  const state = resume?.waiting ?? (resume?.busy ? 'Answering' : null)
  const resumeLabel = resume ? `${state ?? 'Continue'}: ${resume.title}` : ''
  const onAskKey = (event: KeyboardEvent<HTMLButtonElement>) => {
    if (event.key.length !== 1 || event.key === ' ') return
    if (event.metaKey || event.ctrlKey || event.altKey) return
    event.preventDefault()
    onAsk(event.key)
  }
  const hint = shortcut ? (
    <kbd className="agnes-launcher__kbd" aria-hidden>
      {dockShortcutLabel()}
    </kbd>
  ) : null
  return (
    <div className={`agnes-launcher ${className}`}>
      <div className="agnes-launcher__column" style={chatColumn}>
        {note && <p className="agnes-launcher__note">{note}</p>}
        <AiBeam active={false} ready={hovered} radius={26}>
          <div
            className="agnes-launcher__field"
            onPointerEnter={(event) => event.pointerType === 'mouse' && setHovered(true)}
            onPointerLeave={() => setHovered(false)}
          >
            <button
              ref={resume ? undefined : ref}
              type="button"
              className="agnes-launcher__ask"
              aria-expanded={controls ? false : undefined}
              aria-controls={controls}
              aria-keyshortcuts={resume || !shortcut ? undefined : 'Meta+J Control+J'}
              onClick={() => onAsk()}
              onKeyDown={onAskKey}
            >
              <AgnesSparkle size={18} />
              <span className="agnes-launcher__placeholder" title={askLabel}>
                {askLabel}
              </span>
              {!resume && hint}
            </button>
            {resume && (
              <button
                ref={ref}
                type="button"
                className="agnes-launcher__resume"
                data-state={resume.waiting ? 'waiting' : resume.busy ? 'busy' : undefined}
                aria-label={resumeLabel}
                aria-expanded={controls ? false : undefined}
                aria-controls={controls}
                aria-keyshortcuts={shortcut ? 'Meta+J Control+J' : undefined}
                onClick={resume.onOpen}
              >
                {resume.waiting ? (
                  <StatusMark tone="needs-you" label={resume.waiting} size="sm" />
                ) : resume.busy ? (
                  <>
                    <span className="agnes-launcher__pulse" aria-hidden />
                    <span className="agnes-launcher__verb">Answering</span>
                  </>
                ) : (
                  <span className="agnes-launcher__verb">Continue</span>
                )}
                <span className="agnes-launcher__title" title={resume.title}>
                  {resume.title}
                </span>
                {hint}
              </button>
            )}
          </div>
        </AiBeam>
      </div>
    </div>
  )
})

export interface DockSeamProps {
  orientation: 'horizontal' | 'vertical'
  label: string
  value: number
  min: number
  max: number
  step?: number
  bigStep?: number
  measure: (event: { clientX: number; clientY: number }) => number
  onChange: (value: number) => void
  onCommit?: (value: number) => void
  onReset?: () => void
  className?: string
  style?: CSSProperties
  controls?: string
}

export function DockSeam({
  orientation,
  label,
  value,
  min,
  max,
  step = 16,
  bigStep = 64,
  measure,
  onChange,
  onCommit,
  onReset,
  className = '',
  style,
  controls,
}: DockSeamProps) {
  const dragging = useRef(false)
  const latest = useRef(value)
  latest.current = value
  useEffect(
    () => () => {
      if (dragging.current) delete document.documentElement.dataset.viewerResizing
    },
    [],
  )
  const clamp = (next: number) => Math.round(Math.min(max, Math.max(min, next)))
  const end = (event: PointerEvent<HTMLDivElement>) => {
    if (!dragging.current) return
    dragging.current = false
    delete document.documentElement.dataset.viewerResizing
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
    onCommit?.(latest.current)
  }
  const vertical = orientation === 'vertical'
  const grow = vertical ? 'ArrowLeft' : 'ArrowUp'
  const shrink = vertical ? 'ArrowRight' : 'ArrowDown'
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const by = event.shiftKey ? bigStep : step
    const moves: Record<string, number> = {
      [grow]: value + by,
      [shrink]: value - by,
      Home: max,
      End: min,
    }
    if (!(event.key in moves)) return
    event.preventDefault()
    const next = clamp(moves[event.key]!)
    onChange(next)
    onCommit?.(next)
  }
  return (
    <div
      role="separator"
      aria-orientation={vertical ? 'vertical' : 'horizontal'}
      aria-controls={controls}
      aria-label={label}
      aria-valuemin={min}
      aria-valuemax={max}
      aria-valuenow={value}
      tabIndex={0}
      className={`agnes-dock-seam tw:z-10 tw:flex tw:shrink-0 tw:touch-none tw:items-center tw:justify-center tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring ${
        vertical
          ? 'agnes-dock-seam--vertical'
          : 'agnes-dock-seam--horizontal tw:h-3 tw:cursor-ns-resize'
      } ${className}`}
      style={style}
      onPointerDown={(event) => {
        if (event.button !== 0) return
        event.preventDefault()
        event.currentTarget.setPointerCapture?.(event.pointerId)
        dragging.current = true
        document.documentElement.dataset.viewerResizing = ''
      }}
      onPointerMove={(event) => {
        if (dragging.current) onChange(clamp(measure(event)))
      }}
      onPointerUp={end}
      onPointerCancel={end}
      onLostPointerCapture={end}
      onKeyDown={onKeyDown}
      onDoubleClick={onReset}
    >
      <span aria-hidden className="agnes-dock-seam__grip" />
    </div>
  )
}

const MOVE_STEP = 24
const MOVES: Record<string, [number, number]> = {
  ArrowLeft: [MOVE_STEP, 0],
  ArrowRight: [-MOVE_STEP, 0],
  ArrowUp: [0, MOVE_STEP],
  ArrowDown: [0, -MOVE_STEP],
}

// Resizing keeps the window's top-left corner where it is: the size changes
// first, within its minimum, and the right and bottom offsets follow by
// exactly as much, so a window never slides when it hits its minimum.
function grow(from: FloatBox, dx: number, dy: number): FloatBox {
  const width = Math.max(FLOAT_MIN.width, from.width + dx)
  const height = Math.max(FLOAT_MIN.height, from.height + dy)
  return {
    width,
    height,
    right: from.right - (width - from.width),
    bottom: from.bottom - (height - from.height),
  }
}

export interface FloatWindowOptions {
  box: FloatBox | null
  area: () => { width: number; height: number } | null
  onBox: (box: FloatBox) => void
  enabled?: boolean
}

export interface FloatWindow {
  ref: (element: HTMLElement | null) => void
  style: CSSProperties | undefined
  moveHandle: ReactNode
  sizeHandle: ReactNode
}

// Moving and resizing a floating dock, as a hook so a host can float the very
// element it already renders. Re-parenting would reload what is inside (the
// designer's chat is a frame), so the host keeps its element and adds these.
export function useFloatWindow({
  box,
  area,
  onBox,
  enabled = true,
}: FloatWindowOptions): FloatWindow {
  const start = box ?? FLOAT_DEFAULT
  const live = useRef(start)
  const self = useRef<HTMLElement | null>(null)
  const drag = useRef<{ x: number; y: number; from: FloatBox; mode: 'move' | 'size' } | null>(null)
  const fit = (next: FloatBox) => {
    const room = area()
    return room ? clampFloat(next, room) : next
  }
  const paint = (next: FloatBox) => {
    live.current = next
    const element = self.current
    if (!element || !enabled) return
    element.style.right = `${next.right}px`
    element.style.bottom = `${next.bottom}px`
    element.style.width = `${next.width}px`
    element.style.height = `${next.height}px`
  }
  const fitRef = useRef(fit)
  const paintRef = useRef(paint)
  useEffect(() => {
    fitRef.current = fit
    paintRef.current = paint
  })
  const startKey = `${start.right}:${start.bottom}:${start.width}:${start.height}`
  useEffect(() => {
    if (!enabled) return
    const refit = () => paintRef.current(fitRef.current(live.current))
    live.current = start
    refit()
    window.addEventListener('resize', refit)
    return () => window.removeEventListener('resize', refit)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- repaint when the saved box or mode changes
  }, [startKey, enabled])
  const down = (mode: 'move' | 'size') => (event: PointerEvent<HTMLElement>) => {
    if (event.button !== 0) return
    event.preventDefault()
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { x: event.clientX, y: event.clientY, from: live.current, mode }
    document.documentElement.dataset.viewerResizing = ''
  }
  const move = (event: PointerEvent<HTMLElement>) => {
    const from = drag.current
    if (!from) return
    const dx = event.clientX - from.x
    const dy = event.clientY - from.y
    paint(
      fit(
        from.mode === 'move'
          ? { ...from.from, right: from.from.right - dx, bottom: from.from.bottom - dy }
          : grow(from.from, dx, dy),
      ),
    )
  }
  const up = (event: PointerEvent<HTMLElement>) => {
    if (!drag.current) return
    drag.current = null
    delete document.documentElement.dataset.viewerResizing
    if (event.currentTarget.hasPointerCapture?.(event.pointerId))
      event.currentTarget.releasePointerCapture(event.pointerId)
    onBox(live.current)
  }
  const keys = (mode: 'move' | 'size') => (event: KeyboardEvent<HTMLElement>) => {
    const step = MOVES[event.key]
    if (!step) return
    event.preventDefault()
    const [dx, dy] = step
    const now = live.current
    const next = fit(
      mode === 'move'
        ? { ...now, right: now.right + dx, bottom: now.bottom + dy }
        : grow(now, -dx, -dy),
    )
    paint(next)
    onBox(next)
  }
  useEffect(
    () => () => {
      if (drag.current) delete document.documentElement.dataset.viewerResizing
    },
    [],
  )
  const ref = (element: HTMLElement | null) => {
    self.current = element
  }
  if (!enabled) return { ref, style: undefined, moveHandle: null, sizeHandle: null }
  return {
    ref,
    style: { right: start.right, bottom: start.bottom, width: start.width, height: start.height },
    moveHandle: (
      <Button
        type="button"
        variant="invisible"
        aria-roledescription="move handle"
        aria-label="Move the window. Drag it, or use the arrow keys."
        className="tw:flex tw:h-4 tw:min-h-0 tw:w-full tw:shrink-0 tw:cursor-grab tw:touch-none tw:items-center tw:justify-center tw:rounded-none tw:p-0 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring tw:active:cursor-grabbing"
        onPointerDown={down('move')}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
        onLostPointerCapture={up}
        onKeyDown={keys('move')}
      >
        <span aria-hidden className="tw:h-1 tw:w-9 tw:rounded-full tw:bg-border" />
      </Button>
    ),
    sizeHandle: (
      <Button
        type="button"
        variant="invisible"
        aria-roledescription="resize handle"
        aria-label="Resize the window. Drag it, or use the arrow keys."
        className="agnes-dock-corner tw:absolute tw:right-0 tw:bottom-0 tw:z-10 tw:min-h-0 tw:touch-none tw:rounded-none tw:p-0 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
        onPointerDown={down('size')}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
        onLostPointerCapture={up}
        onKeyDown={keys('size')}
      >
        <svg
          aria-hidden
          viewBox="0 0 10 10"
          width="10"
          height="10"
          className="tw:text-muted-foreground"
        >
          <path d="M9 3 3 9M9 6 6 9" stroke="currentColor" strokeWidth="1.2" fill="none" />
        </svg>
      </Button>
    ),
  }
}

export const floatSurfaceClass =
  'agnes-dock-float tw:flex tw:flex-col tw:overflow-hidden tw:rounded-xl tw:border tw:border-border tw:bg-background tw:shadow-lg'

export interface DockWindowProps extends Omit<FloatWindowOptions, 'enabled'> {
  label: string
  onHide?: () => void
  children: ReactNode
}

export function DockWindow({ box, area, onBox, label, onHide, children }: DockWindowProps) {
  const float = useFloatWindow({ box, area, onBox })
  const region = useRef<HTMLElement | null>(null)
  return (
    <section
      ref={(element) => {
        region.current = element
        float.ref(element)
      }}
      aria-label={label}
      className={`tw:absolute ${floatSurfaceClass}`}
      style={float.style}
      onKeyDown={onHide ? (event) => dockEscape(event, onHide, () => region.current) : undefined}
    >
      {float.moveHandle}
      <div className="tw:flex tw:min-h-0 tw:flex-1 tw:flex-col">{children}</div>
      {float.sizeHandle}
    </section>
  )
}

// ⌘J / Ctrl+J toggles the dock from anywhere on the page. Esc hides it from
// inside, except that the first Esc in a half-typed message only leaves the
// box, so a stray Esc never folds away what someone is writing.
export const embeddedDockShortcut = 'agnes:embedded-dock-shortcut'

export function useDockShortcut(enabled: boolean, toggle: () => void): void {
  const latest = useRef(toggle)
  useEffect(() => {
    latest.current = toggle
  })
  useEffect(() => {
    if (!enabled) return
    const modalOpen = () => document.querySelector('[aria-modal="true"]') !== null
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (!isDockShortcut(event) || event.defaultPrevented) return
      event.preventDefault()
      if (!modalOpen()) latest.current()
    }
    // Our own embedded pages (the designer's chat) pass the shortcut up, since
    // a key pressed inside a frame never reaches this window.
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin) return
      const data: unknown = event.data
      if (
        typeof data === 'object' &&
        data !== null &&
        (data as { type?: unknown }).type === embeddedDockShortcut &&
        !modalOpen()
      )
        latest.current()
    }
    window.addEventListener('keydown', onKey)
    window.addEventListener('message', onMessage)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('message', onMessage)
    }
  }, [enabled])
}

export function dockEscape(
  event: KeyboardEvent<Element>,
  hide: () => void,
  region: () => HTMLElement | null,
): void {
  if (event.key !== 'Escape' || event.defaultPrevented || event.nativeEvent.isComposing) return
  const target = event.target as HTMLElement
  const typed =
    (target instanceof HTMLTextAreaElement || target instanceof HTMLInputElement) &&
    target.value.trim() !== ''
  event.preventDefault()
  if (typed) {
    region()?.focus()
    return
  }
  hide()
}
