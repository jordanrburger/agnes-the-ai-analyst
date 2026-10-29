import { ToggleGroup } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ComponentProps, type CSSProperties } from 'react'
import { useLookNext } from './look'
import './Segmented.css'

interface Box {
  x: number
  y: number
  w: number
  h: number
}

interface Drop {
  from: number
  to: number
  key: number
}

type Direction = 'left' | 'right' | 'none'

const sameBox = (a: Box | null, b: Box | null) =>
  a === b || (!!a && !!b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h)

function activeBox(root: HTMLElement, selector: string): Box | null {
  const on = root.querySelector<HTMLElement>(selector)
  if (!on) return null
  const outer = root.getBoundingClientRect()
  const inner = on.getBoundingClientRect()
  return {
    x: inner.left - outer.left - root.clientLeft + root.scrollLeft,
    y: inner.top - outer.top - root.clientTop,
    w: inner.width,
    h: inner.height,
  }
}

export function GooPill({
  selector = ':scope > [data-state="on"]',
  attribute = 'data-state',
}: {
  selector?: string
  attribute?: string
}) {
  const id = `goo-${useId().replace(/:/g, '')}`
  const layer = useRef<HTMLSpanElement | null>(null)
  const last = useRef<Box | null>(null)
  const [pill, setPill] = useState<Box | null>(null)
  const [drop, setDrop] = useState<Drop | null>(null)
  const [direction, setDirection] = useState<Direction>('none')
  const [span, setSpan] = useState(0)
  const next = useLookNext()

  useEffect(() => {
    const root = layer.current?.parentElement
    if (!root || !next) return
    const place = (moved: boolean) => {
      const box = activeBox(root, selector)
      const before = last.current
      if (moved && box && before && Math.abs(before.x - box.x) > 1) {
        setDirection(box.x > before.x ? 'right' : 'left')
        setDrop({ from: before.x + before.w / 2, to: box.x + box.w / 2, key: Date.now() })
      }
      setSpan(root.clientWidth)
      if (sameBox(before, box)) return
      last.current = box
      setPill(box)
    }
    place(false)
    if (typeof ResizeObserver === 'undefined' || typeof MutationObserver === 'undefined') return
    const resize = new ResizeObserver(() => place(false))
    resize.observe(root)
    const states = new MutationObserver(() => place(true))
    states.observe(root, {
      attributes: true,
      subtree: true,
      childList: true,
      attributeFilter: [attribute],
    })
    return () => {
      resize.disconnect()
      states.disconnect()
    }
  }, [selector, attribute, next])

  const pillStyle = pill
    ? ({
        left: `${pill.x}px`,
        right: `${Math.max(0, span - pill.x - pill.w)}px`,
        top: `${pill.y}px`,
        height: `${pill.h}px`,
      } as CSSProperties)
    : { opacity: 0 }

  return (
    <span ref={layer} className="segmented__layer" aria-hidden="true">
      <svg className="segmented__defs" width="0" height="0">
        <filter id={id}>
          <feGaussianBlur in="SourceGraphic" stdDeviation="3.5" result="blur" />
          <feColorMatrix
            in="blur"
            mode="matrix"
            values="1 0 0 0 0  0 1 0 0 0  0 0 1 0 0  0 0 0 22 -9"
            result="goo"
          />
          <feComposite in="SourceGraphic" in2="goo" operator="atop" />
        </filter>
      </svg>
      <span className="segmented__goo" style={{ filter: `url(#${id})` }}>
        <span className="segmented__pill" data-direction={direction} style={pillStyle} />
        {drop && pill && (
          <span
            key={drop.key}
            className="segmented__drop"
            style={
              {
                '--from': `${drop.from}px`,
                '--to': `${drop.to}px`,
                '--size': `${Math.round(pill.h * 0.78)}px`,
                top: `${pill.y + pill.h / 2}px`,
              } as CSSProperties
            }
            onAnimationEnd={() => setDrop(null)}
          />
        )}
      </span>
    </span>
  )
}

export function Segmented({ className, children, ...rest }: ComponentProps<typeof ToggleGroup>) {
  return (
    <ToggleGroup {...rest} className={className ? `segmented ${className}` : 'segmented'}>
      <GooPill />
      {children}
    </ToggleGroup>
  )
}

Segmented.Item = ToggleGroup.Item
