import { createPortal } from 'react-dom'
import { Button, DropdownMenu } from '@keboola/design'
import { Check, EyeOff, GripVertical } from '@keboola/design/icons'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { IconButton } from './IconButton'
import { Segmented } from './Segmented'
import './LandingPage.css'

export type LandingWidth = 'half' | 'full'

export interface LandingArrangeItem {
  key: string
  label: string
  width?: LandingWidth
  node: ReactNode
  tools?: ReactNode
  note?: ReactNode
  loading?: boolean
}

export interface LandingArrangeHidden {
  key: string
  label: string
}

export interface LandingArrangeProps {
  label: string
  items: LandingArrangeItem[]
  editing?: boolean
  kind?: 'sections' | 'tiles'
  hidden?: LandingArrangeHidden[]
  restoreFrom?: string
  trailing?: ReactNode
  memory?: string
  onReorder?: (keys: string[]) => void
  onWidth?: (key: string, width: LandingWidth) => void
  onHide?: (key: string) => void
}

const ARRANGE_ADD_ATTR = 'data-arrange-add'

type Span = 'full' | 'half' | 'alone'

export function arrangeSpans(widths: LandingWidth[]): Span[] {
  const spans: Span[] = []
  for (let i = 0; i < widths.length; i++) {
    if (widths[i] !== 'half') {
      spans.push('full')
      continue
    }
    if (widths[i + 1] === 'half') {
      spans.push('half', 'half')
      i++
      continue
    }
    spans.push('alone')
  }
  return spans
}

interface Drag {
  key: string
  pointerId: number
  grabX: number
  grabY: number
  x: number
  y: number
}

interface Box {
  left: number
  top: number
  width: number
  height: number
}

const boxOf = (el: HTMLElement): Box => ({
  left: el.offsetLeft,
  top: el.offsetTop,
  width: el.offsetWidth,
  height: el.offsetHeight,
})

const reduced = () =>
  typeof window !== 'undefined' &&
  typeof window.matchMedia === 'function' &&
  window.matchMedia('(prefers-reduced-motion: reduce)').matches

const EASE = 'cubic-bezier(0.2, 0.8, 0.2, 1)'
const EDGE = 72

function scrollParent(el: HTMLElement | null): HTMLElement {
  let node = el?.parentElement ?? null
  while (node) {
    const { overflowY } = getComputedStyle(node)
    if ((overflowY === 'auto' || overflowY === 'scroll') && node.scrollHeight > node.clientHeight)
      return node
    node = node.parentElement
  }
  return (document.scrollingElement as HTMLElement | null) ?? document.documentElement
}

const sameOrder = (a: string[], b: string[]) =>
  a.length === b.length && a.every((key, i) => key === b[i])

const heightsKey = (memory: string) => `agnes.arrange.heights.${memory}`

const sizeOf = (key: string, span: string) =>
  `${key}:${span}:${typeof window === 'undefined' ? 0 : Math.round(window.innerWidth / 160)}`

function readHeights(memory: string | undefined): Record<string, number> {
  if (!memory) return {}
  try {
    const parsed = JSON.parse(localStorage.getItem(heightsKey(memory)) ?? '{}') as unknown
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(
        (entry): entry is [string, number] => typeof entry[1] === 'number',
      ),
    )
  } catch {
    return {}
  }
}

function useHeights(memory: string | undefined) {
  const heights = useRef<Record<string, number> | null>(null)
  if (heights.current === null) heights.current = readHeights(memory)
  const timer = useRef(0)
  const remember = useCallback(
    (size: string, height: number) => {
      const known = heights.current ?? {}
      if (!memory || Math.abs((known[size] ?? 0) - height) < 2) return
      heights.current = { ...known, [size]: Math.round(height) }
      window.clearTimeout(timer.current)
      timer.current = window.setTimeout(() => {
        try {
          localStorage.setItem(heightsKey(memory), JSON.stringify(heights.current))
        } catch {
          return
        }
      }, 400)
    },
    [memory],
  )
  useEffect(() => () => window.clearTimeout(timer.current), [])
  return { heights, remember }
}

export function LandingArrange({
  label,
  items,
  editing = false,
  kind = 'sections',
  hidden = [],
  restoreFrom = 'Add section',
  trailing,
  memory,
  onReorder,
  onWidth,
  onHide,
}: LandingArrangeProps) {
  const root = useRef<HTMLDivElement | null>(null)
  const nodes = useRef(new Map<string, HTMLDivElement>())
  const boxes = useRef(new Map<string, Box>())
  const drag = useRef<Drag | null>(null)
  const frame = useRef(0)
  const reveal = useRef<{ key: string; from: string } | null>(null)
  const focusAfter = useRef<{ key: string; target: 'add' | 'grip' } | null>(null)
  const [dragKey, setDragKey] = useState<string | null>(null)
  const [preview, setPreview] = useState<string[] | null>(null)
  const [said, setSaid] = useState('')
  const { heights, remember } = useHeights(memory)
  const tiles = kind === 'tiles'
  const hiddenKeys = hidden.map((section) => section.key).join(',')
  const [seenHidden, setSeenHidden] = useState(hiddenKeys)
  if (seenHidden !== hiddenKeys) {
    setSeenHidden(hiddenKeys)
    const before = new Set(seenHidden.split(','))
    const back = editing ? items.find((item) => before.has(item.key)) : undefined
    if (back) {
      focusAfter.current = { key: back.key, target: 'grip' }
      setSaid(`${back.label} shown`)
    }
  }

  const keys = items.map((item) => item.key)
  const order = preview ?? keys
  const byKey = new Map(items.map((item) => [item.key, item]))
  const shown = order.flatMap((key) => {
    const item = byKey.get(key)
    return item ? [item] : []
  })
  const spans: Span[] = tiles
    ? shown.map(() => 'half')
    : arrangeSpans(shown.map((item) => item.width ?? 'full'))

  const place = useCallback(() => {
    const current = drag.current
    const box = root.current
    const el = current ? nodes.current.get(current.key) : undefined
    if (!current || !box || !el) return
    const outer = box.getBoundingClientRect()
    const x = current.x - current.grabX - outer.left - el.offsetLeft
    const y = current.y - current.grabY - outer.top - el.offsetTop
    el.style.transform = `translate(${x}px, ${y}px)`
  }, [])

  const aim = useCallback(() => {
    const current = drag.current
    const box = root.current
    if (!current || !box) return
    const outer = box.getBoundingClientRect()
    const px = current.x - outer.left
    const py = current.y - outer.top
    const own = nodes.current.get(current.key)
    if (own) {
      const b = boxOf(own)
      if (px >= b.left && px <= b.left + b.width && py >= b.top && py <= b.top + b.height) return
    }
    setPreview((prev) => {
      const now = prev ?? keys
      const rest = now.filter((key) => key !== current.key)
      let best = -1
      let bestDistance = Infinity
      let after = false
      rest.forEach((key, index) => {
        const el = nodes.current.get(key)
        if (!el) return
        const b = boxOf(el)
        const dx = Math.max(b.left - px, 0, px - (b.left + b.width))
        const dy = Math.max(b.top - py, 0, py - (b.top + b.height))
        const distance = Math.hypot(dx, dy)
        if (distance < bestDistance) {
          bestDistance = distance
          best = index
          const half = b.width < outer.width * 0.75
          after = half ? px > b.left + b.width / 2 : py > b.top + b.height / 2
        }
      })
      if (best < 0) return prev
      const next = [...rest]
      next.splice(best + (after ? 1 : 0), 0, current.key)
      return sameOrder(next, now) ? prev : next
    })
  }, [keys])

  useLayoutEffect(() => {
    const animate = !reduced()
    const moved = reveal.current
    if (moved && moved.from !== keys.join()) {
      reveal.current = null
      const el = nodes.current.get(moved.key)
      el?.getAnimations?.().forEach((animation) => animation.cancel())
      const grip = el?.querySelector<HTMLElement>('.landing-arrange__grip') ?? el
      grip?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
    }
    const want = focusAfter.current
    if (want) {
      const target =
        want.target === 'grip'
          ? nodes.current.get(want.key)?.querySelector<HTMLElement>('.landing-arrange__grip')
          : document.querySelector<HTMLElement>(`[${ARRANGE_ADD_ATTR}]`)
      if (target) {
        focusAfter.current = null
        target.focus({ preventScroll: true })
        if (want.target === 'grip') target.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
      }
    }
    const next = new Map<string, Box>()
    nodes.current.forEach((el, key) => {
      const box = boxOf(el)
      next.set(key, box)
      const before = boxes.current.get(key)
      if (!animate || !before || key === dragKey) return
      const dx = before.left - box.left
      const dy = before.top - box.top
      if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return
      el.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: 'none' }], {
        duration: 220,
        easing: EASE,
      })
    })
    boxes.current = next
    place()
  })

  const loadingKeys = items
    .filter((item) => item.loading)
    .map((item) => item.key)
    .join()
  const shownKeys = keys.join()
  useEffect(() => {
    if (!memory || editing || typeof ResizeObserver === 'undefined') return
    const loading = new Set(loadingKeys.split(','))
    const watch = new ResizeObserver((entries) => {
      entries.forEach((entry) => {
        const item = (entry.target as HTMLElement).parentElement
        const key = item?.dataset.key
        if (!item || !key || loading.has(key)) return
        remember(sizeOf(key, item.dataset.span ?? 'full'), item.offsetHeight)
      })
    })
    nodes.current.forEach((el) => {
      const body = el.querySelector<HTMLElement>(':scope > .landing-arrange__body')
      if (body) watch.observe(body)
    })
    return () => watch.disconnect()
  }, [memory, editing, loadingKeys, shownKeys, remember])

  useEffect(() => () => cancelAnimationFrame(frame.current), [])

  const scrollLoop = useCallback(() => {
    const current = drag.current
    if (!current) return
    const parent = scrollParent(root.current)
    const top = parent === document.scrollingElement ? 0 : parent.getBoundingClientRect().top
    const bottom =
      parent === document.scrollingElement
        ? window.innerHeight
        : parent.getBoundingClientRect().bottom
    const step =
      current.y < top + EDGE
        ? -Math.ceil(((top + EDGE - current.y) / EDGE) * 14)
        : current.y > bottom - EDGE
          ? Math.ceil(((current.y - (bottom - EDGE)) / EDGE) * 14)
          : 0
    if (step) {
      parent.scrollBy(0, step)
      place()
      aim()
    }
    frame.current = requestAnimationFrame(scrollLoop)
  }, [aim, place])

  const finish = (commit: boolean) => {
    const current = drag.current
    if (!current) return
    cancelAnimationFrame(frame.current)
    drag.current = null
    const el = nodes.current.get(current.key)
    const final = commit ? (preview ?? keys) : keys
    if (el) {
      const from = el.style.transform
      el.style.transform = ''
      if (from && !reduced())
        el.animate([{ transform: from }, { transform: 'none' }], { duration: 200, easing: EASE })
    }
    setDragKey(null)
    setPreview(null)
    document.documentElement.removeAttribute('data-arranging')
    const item = byKey.get(current.key)
    if (commit && !sameOrder(final, keys)) {
      onReorder?.(final)
      if (item)
        setSaid(`${item.label} moved to ${final.indexOf(current.key) + 1} of ${final.length}`)
    } else if (!commit && item) setSaid(`${item.label} stays where it was`)
  }
  const finishRef = useRef(finish)
  finishRef.current = finish

  useEffect(() => {
    if (!dragKey) return
    const cancel = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape') return
      event.preventDefault()
      event.stopPropagation()
      finishRef.current(false)
    }
    window.addEventListener('keydown', cancel, true)
    return () => window.removeEventListener('keydown', cancel, true)
  }, [dragKey])

  const start = (key: string) => (event: PointerEvent<HTMLDivElement>) => {
    if (!editing || !onReorder || event.button !== 0) return
    if ((event.target as HTMLElement).closest('.landing-arrange__control')) return
    const el = nodes.current.get(key)
    if (!el) return
    event.preventDefault()
    event.stopPropagation()
    try {
      event.currentTarget.setPointerCapture(event.pointerId)
    } catch {
      drag.current = null
    }
    const rect = el.getBoundingClientRect()
    drag.current = {
      key,
      pointerId: event.pointerId,
      grabX: event.clientX - rect.left,
      grabY: event.clientY - rect.top,
      x: event.clientX,
      y: event.clientY,
    }
    reveal.current = null
    setDragKey(key)
    setPreview(keys)
    document.documentElement.setAttribute('data-arranging', '')
    frame.current = requestAnimationFrame(scrollLoop)
  }

  const move = (event: PointerEvent<HTMLDivElement>) => {
    const current = drag.current
    if (!current || current.pointerId !== event.pointerId) return
    current.x = event.clientX
    current.y = event.clientY
    place()
    aim()
  }

  const step = (key: string) => (event: KeyboardEvent<HTMLButtonElement>) => {
    if (!onReorder) return
    const by =
      event.key === 'ArrowUp' || event.key === 'ArrowLeft'
        ? -1
        : event.key === 'ArrowDown' || event.key === 'ArrowRight'
          ? 1
          : 0
    if (!by) return
    event.preventDefault()
    const from = keys.indexOf(key)
    const to = from + by
    const item = byKey.get(key)
    if (from < 0 || to < 0 || to >= keys.length) {
      if (item) setSaid(`${item.label} is already ${to < 0 ? 'first' : 'last'}`)
      return
    }
    const next = [...keys]
    next.splice(from, 1)
    next.splice(to, 0, key)
    reveal.current = { key, from: keys.join() }
    onReorder(next)
    if (item) setSaid(`${item.label} moved to ${to + 1} of ${next.length}`)
  }

  const nodeRef = (key: string) => (el: HTMLDivElement | null) => {
    if (el) nodes.current.set(key, el)
    else nodes.current.delete(key)
  }

  const hide = (item: LandingArrangeItem) => {
    if (!onHide) return
    const add = document.querySelector(`[${ARRANGE_ADD_ATTR}]`)
    focusAfter.current = add ? { key: item.key, target: 'add' } : null
    onHide(item.key)
    setSaid(
      add ? `${item.label} hidden · Add it back from + ${restoreFrom}` : `${item.label} hidden`,
    )
  }

  const reserve = (item: LandingArrangeItem, span: Span): CSSProperties | undefined => {
    if (!item.loading) return undefined
    const known = heights.current?.[sizeOf(item.key, span)]
    return known ? { minHeight: known } : undefined
  }

  return (
    <div
      className={tiles ? 'landing-arrange metric-tile-frame' : 'landing-arrange'}
      data-kind={kind}
      data-editing={editing ? '' : undefined}
      data-dragging={dragKey ? '' : undefined}
    >
      <div
        ref={root}
        className={tiles ? 'landing-arrange__grid metric-tile-grid' : 'landing-arrange__grid'}
        role="group"
        aria-label={label}
      >
        {shown.map((item, index) => {
          const span = spans[index] ?? 'full'
          const dragging = item.key === dragKey
          return (
            <div
              key={item.key}
              ref={nodeRef(item.key)}
              className="landing-arrange__item"
              data-key={item.key}
              data-span={span}
              data-dragging={dragging ? '' : undefined}
              style={reserve(item, span)}
            >
              {editing && (
                <div
                  className="landing-arrange__bar"
                  onPointerDown={start(item.key)}
                  onPointerMove={move}
                  onPointerUp={() => finish(true)}
                  onPointerCancel={() => finish(false)}
                  onLostPointerCapture={() => finish(true)}
                >
                  <button
                    type="button"
                    className="landing-arrange__grip"
                    aria-label={`Move ${item.label}`}
                    aria-keyshortcuts={tiles ? 'ArrowLeft ArrowRight' : 'ArrowUp ArrowDown'}
                    title="Drag to move, or use the arrow keys"
                    onKeyDown={step(item.key)}
                  >
                    <GripVertical size={16} aria-hidden />
                  </button>
                  {!tiles && (
                    <span className="landing-arrange__controls">
                      {span === 'alone' && onWidth && (
                        <span className="landing-arrange__note">
                          Fills the row until another half joins
                        </span>
                      )}
                      {item.tools && <span className="landing-arrange__control">{item.tools}</span>}
                      {onWidth && (
                        <Segmented
                          type="single"
                          size="small"
                          className="landing-arrange__control landing-arrange__width"
                          aria-label={`${item.label} width`}
                          value={item.width ?? 'full'}
                          onValueChange={(value: string) =>
                            value && onWidth(item.key, value as LandingWidth)
                          }
                        >
                          <Segmented.Item value="half">Half</Segmented.Item>
                          <Segmented.Item value="full">Full</Segmented.Item>
                        </Segmented>
                      )}
                      {onHide && (
                        <span className="landing-arrange__control">
                          <IconButton
                            variant="invisible"
                            size="icon-sm"
                            label={`Hide ${item.label}`}
                            onClick={() => hide(item)}
                          >
                            <EyeOff size={16} aria-hidden />
                          </IconButton>
                        </span>
                      )}
                    </span>
                  )}
                </div>
              )}
              {item.note && <div className="landing-arrange__flag">{item.note}</div>}
              <div className="landing-arrange__body" aria-busy={item.loading ? true : undefined}>
                {item.node}
              </div>
            </div>
          )
        })}
        {trailing}
        {dragKey && <DropSlot el={nodes.current.get(dragKey)} order={order.join()} />}
      </div>
      <span className="tw:sr-only" aria-live="polite">
        {said}
      </span>
    </div>
  )
}

function DropSlot({ el, order }: { el: HTMLDivElement | undefined; order: string }) {
  const [box, setBox] = useState<Box | null>(null)
  useLayoutEffect(() => {
    if (el) setBox(boxOf(el))
  }, [el, order])
  if (!box) return null
  return (
    <div
      className="landing-arrange__slot"
      aria-hidden="true"
      style={{ left: box.left, top: box.top, width: box.width, height: box.height }}
    />
  )
}

export function LandingArrangeBar({
  title,
  hint,
  children,
}: {
  title: string
  hint?: string
  children: ReactNode
}) {
  const card = useRef<HTMLDivElement | null>(null)
  useEffect(() => {
    const html = document.documentElement
    html.setAttribute('data-arrange-bar', '')
    card.current?.focus({ preventScroll: true })
    return () => html.removeAttribute('data-arrange-bar')
  }, [])
  return (
    <>
      <div className="landing-arrange-bar__clearance" aria-hidden="true" />
      {createPortal(
        <div className="landing-arrange-bar">
          <div
            ref={card}
            className="landing-arrange-bar__card"
            role="group"
            aria-label={title}
            tabIndex={-1}
          >
            <span className="landing-arrange-bar__text">
              <span className="landing-arrange-bar__title">{title}</span>
              {hint && <span className="landing-arrange-bar__hint">{hint}</span>}
            </span>
            <span className="landing-arrange-bar__actions">{children}</span>
          </div>
        </div>,
        document.body,
      )}
    </>
  )
}

export interface LandingArrangeOption {
  key: string
  label: string
  description?: string
  icon?: ReactNode
  current?: boolean
}

export function LandingArrangeMenu({
  label,
  icon,
  heading,
  options,
  empty,
  count,
  countLabel,
  add = false,
  keepFocus = false,
  onSelect,
}: {
  label: string
  icon: ReactNode
  heading: string
  options: LandingArrangeOption[]
  empty?: string
  count?: number
  countLabel?: string
  add?: boolean
  keepFocus?: boolean
  onSelect: (key: string) => void
}) {
  const picked = useRef(false)
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return
    const html = document.documentElement
    html.setAttribute('data-arrange-menu', '')
    return () => html.removeAttribute('data-arrange-menu')
  }, [open])
  return (
    <DropdownMenu open={open} onOpenChange={setOpen}>
      <DropdownMenu.Trigger asChild>
        <Button
          variant="invisible"
          size="small"
          aria-label={count ? `${label}, ${countLabel ?? count}` : label}
          {...(add ? { [ARRANGE_ADD_ATTR]: '' } : {})}
        >
          {icon}
          <span className="landing-arrange-bar__label">{label}</span>
          {!!count && (
            <span className="landing-arrange-menu__count" aria-hidden="true">
              {count}
            </span>
          )}
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content
        side="top"
        align="center"
        collisionPadding={16}
        className="landing-arrange-menu"
        onCloseAutoFocus={(event) => {
          if (picked.current && keepFocus) event.preventDefault()
          picked.current = false
        }}
      >
        <DropdownMenu.Label className="landing-arrange-menu__heading">{heading}</DropdownMenu.Label>
        {options.length === 0 ? (
          <p className="landing-arrange-menu__empty">{empty}</p>
        ) : (
          options.map((option) => (
            <DropdownMenu.Item
              key={option.key}
              className="landing-arrange-menu__item"
              aria-current={option.current ? 'true' : undefined}
              onSelect={() => {
                picked.current = true
                onSelect(option.key)
              }}
            >
              {option.icon && (
                <span className="landing-arrange-menu__icon" aria-hidden="true">
                  {option.icon}
                </span>
              )}
              <span className="landing-arrange-menu__text">
                <span className="landing-arrange-menu__name">{option.label}</span>
                {option.description && (
                  <span className="landing-arrange-menu__description">{option.description}</span>
                )}
              </span>
              {option.current && (
                <span className="landing-arrange-menu__current">
                  <Check size={14} aria-hidden />
                  <span className="tw:sr-only">Current layout</span>
                </span>
              )}
            </DropdownMenu.Item>
          ))
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}
