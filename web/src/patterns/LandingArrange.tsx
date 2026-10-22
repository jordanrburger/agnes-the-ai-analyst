import { createPortal } from 'react-dom'
import { GripVertical } from '@keboola/design/icons'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from 'react'
import { Segmented } from './Segmented'
import './LandingPage.css'

export type LandingWidth = 'half' | 'full'

export interface LandingArrangeItem {
  key: string
  label: string
  width: LandingWidth
  node: ReactNode
}

export interface LandingArrangeProps {
  label: string
  items: LandingArrangeItem[]
  editing?: boolean
  onReorder?: (keys: string[]) => void
  onWidth?: (key: string, width: LandingWidth) => void
}

type Span = 'full' | 'half' | 'alone'

export function arrangeSpans(widths: LandingWidth[], editing: boolean): Span[] {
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
    spans.push(editing ? 'alone' : 'full')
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

export function LandingArrange({
  label,
  items,
  editing = false,
  onReorder,
  onWidth,
}: LandingArrangeProps) {
  const root = useRef<HTMLDivElement | null>(null)
  const nodes = useRef(new Map<string, HTMLDivElement>())
  const boxes = useRef(new Map<string, Box>())
  const drag = useRef<Drag | null>(null)
  const frame = useRef(0)
  const [dragKey, setDragKey] = useState<string | null>(null)
  const [preview, setPreview] = useState<string[] | null>(null)
  const [said, setSaid] = useState('')

  const keys = items.map((item) => item.key)
  const order = preview ?? keys
  const byKey = new Map(items.map((item) => [item.key, item]))
  const shown = order.flatMap((key) => {
    const item = byKey.get(key)
    return item ? [item] : []
  })
  const spans = arrangeSpans(
    shown.map((item) => item.width),
    editing,
  )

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
    const final = preview ?? keys
    if (el) {
      const from = el.style.transform
      el.style.transform = ''
      if (from && !reduced())
        el.animate([{ transform: from }, { transform: 'none' }], { duration: 200, easing: EASE })
    }
    setDragKey(null)
    setPreview(null)
    document.documentElement.removeAttribute('data-arranging')
    if (commit && !sameOrder(final, keys)) {
      onReorder?.(final)
      const item = byKey.get(current.key)
      if (item)
        setSaid(`${item.label} moved to ${final.indexOf(current.key) + 1} of ${final.length}`)
    }
  }

  const start = (key: string) => (event: PointerEvent<HTMLDivElement>) => {
    if (!editing || !onReorder || event.button !== 0) return
    if ((event.target as HTMLElement).closest('.landing-arrange__width')) return
    const el = nodes.current.get(key)
    if (!el) return
    event.preventDefault()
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
    if (event.key === 'Escape' && drag.current) {
      event.preventDefault()
      finish(false)
      return
    }
    if (!by) return
    event.preventDefault()
    const from = keys.indexOf(key)
    const to = from + by
    if (from < 0 || to < 0 || to >= keys.length) return
    const next = [...keys]
    next.splice(from, 1)
    next.splice(to, 0, key)
    onReorder(next)
    const item = byKey.get(key)
    if (item) setSaid(`${item.label} moved to ${to + 1} of ${next.length}`)
  }

  const nodeRef = (key: string) => (el: HTMLDivElement | null) => {
    if (el) nodes.current.set(key, el)
    else nodes.current.delete(key)
  }

  return (
    <div
      ref={root}
      className="landing-arrange"
      role="group"
      aria-label={label}
      data-editing={editing ? '' : undefined}
      data-dragging={dragKey ? '' : undefined}
    >
      {shown.flatMap((item, index) => {
        const span = spans[index] ?? 'full'
        const dragging = item.key === dragKey
        return [
          <div
            key={item.key}
            ref={nodeRef(item.key)}
            className="landing-arrange__item"
            data-span={span}
            data-dragging={dragging ? '' : undefined}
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
                  aria-keyshortcuts="ArrowUp ArrowDown"
                  title="Drag to move, or use the arrow keys"
                  onKeyDown={step(item.key)}
                >
                  <GripVertical size={16} aria-hidden />
                </button>
                {onWidth && (
                  <Segmented
                    type="single"
                    size="small"
                    className="landing-arrange__width"
                    aria-label={`${item.label} width`}
                    value={item.width}
                    onValueChange={(value: string) =>
                      value && onWidth(item.key, value as LandingWidth)
                    }
                  >
                    <Segmented.Item value="half">Half</Segmented.Item>
                    <Segmented.Item value="full">Full</Segmented.Item>
                  </Segmented>
                )}
              </div>
            )}
            <div className="landing-arrange__body">{item.node}</div>
          </div>,
          ...(span === 'alone'
            ? [
                <div key={`${item.key}:room`} className="landing-arrange__room" aria-hidden="true">
                  Room for another half-width section
                </div>,
              ]
            : []),
        ]
      })}
      {dragKey && <DropSlot el={nodes.current.get(dragKey)} order={order.join()} />}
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
  return (
    <>
      <div className="landing-arrange-bar__clearance" aria-hidden="true" />
      {createPortal(
        <div className="landing-arrange-bar">
          <div className="landing-arrange-bar__card" role="group" aria-label={title}>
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
